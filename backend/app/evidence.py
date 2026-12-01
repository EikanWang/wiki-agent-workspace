"""Evidence-linked findings and implementation handoffs (agent ↔ web data contract).

Both agents follow the shared skill `agent_skills/evidence-handoff/SKILL.md`:

* the Review Agent (PR Review → Agent review) writes its ```waw-review block as an *object*
  `{schema_version, pr, target_commit, findings: [...], comments: [...]}`; the line comments become suggested drafts
  as before (github_hub.import_agent_reviews), the findings become a *review round* of the PR;
* the Implementation Agent (PR Development) ends with a ```waw-handoff block; it is linked to a commit — the one the
  block names, or the next commit made from the app (pending until then, with the worktree tree it described).

Everything an agent writes goes through `validate_review` / `validate_handoff`: unknown values are normalized, claims
whose evidence is missing keep their text with a weaker status, a violation needs both mapping and clause evidence,
a resolution needs support at the round's commit (for a Block merge finding: evidence, not only a static argument).
What was changed is reported as `warnings`.

Storage (kv_settings): `evidence_rounds:<owner>/<repo>#<n>` (review rounds, newest last) and
`evidence_handoffs:<owner>/<repo>` (handoffs by commit), `evidence_pending:<dev id>` (a handoff waiting for its commit).

Source evidence is read on demand at the cited commit (`GET …/evidence/source`) through the same access as the PR
tab: the owner's GitHub sign-in, then the connected local checkout when it has the commit, else the server's gh login.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from .deps import AppContext
from .errors import ApiError
from .kv import kv_get, kv_put

router = APIRouter()

SCHEMA_VERSION = 1
HANDOFF_BLOCK = "waw-handoff"
_HANDOFF_RE = re.compile(r"```" + HANDOFF_BLOCK + r"[ \t]*\n(.*?)\n```", re.S)
SKILL_PATH = Path(__file__).parent / "agent_skills" / "evidence-handoff" / "SKILL.md"

STATUSES = ("observed", "inferred", "unverified")
STATUS_RANK = {"unverified": 0, "inferred": 1, "observed": 2}
ACTIONS = ("block_merge", "verify_before_merge", "optional_improvement")
CLAIMS = ("static", "runtime_outcome", "root_cause")
CONCLUSIONS = ("violation", "allowed", "mapping_needs_verification", "clause_needs_confirmation")
SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
MAX_FINDINGS = 50
MAX_STEPS = 30
MAX_EVIDENCE = 12
MAX_ROUNDS = 20
MAX_HANDOFFS = 50
MAX_SNIPPET_LINES = 400
MAX_CONTEXT = 200


# ---------------------------------------------------------------------- normalization helpers

def _snake(key: str) -> str:
    """camelCase (as in the requirement's table) → the project's snake_case."""
    return re.sub(r"(?<!^)(?=[A-Z])", "_", key).lower()


def _snakify(v: Any) -> Any:
    if isinstance(v, dict):
        return {_snake(str(k)): _snakify(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_snakify(x) for x in v]
    return v


def _text(v: Any, limit: int = 2000) -> str:
    if v is None:
        return ""
    if not isinstance(v, str):
        v = json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)
    return v.strip()[:limit]


def _texts(v: Any, limit: int = 40) -> list[str]:
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list):
        return []
    return [t for t in (_text(x, 1000) for x in v[:limit]) if t]


def _status(v: Any, default: str = "unverified") -> str:
    s = str(v or "").strip().lower().replace(" ", "_")
    if s in ("needs_verification", "unknown", "unconfirmed"):
        return "unverified"
    return s if s in STATUSES else default


def _action(v: Any) -> str | None:
    s = str(v or "").strip().lower().replace(" ", "_").replace("-", "_")
    alias = {"block": "block_merge", "verify": "verify_before_merge", "optional": "optional_improvement",
             "improvement": "optional_improvement", "nit": "optional_improvement"}
    s = alias.get(s, s)
    return s if s in ACTIONS else None


def weakest(statuses: list[str]) -> str:
    return min(statuses, key=lambda s: STATUS_RANK[s]) if statuses else "unverified"


def clean_path(raw: Any) -> str | None:
    """A repository-relative path, or None (absolute, `..`, empty, control characters)."""
    p = str(raw or "").strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    if not p or p.startswith("/") or any(part in ("..", "") for part in p.split("/")) or re.search(r"[\x00-\x1f]", p):
        return None
    if p.split("/")[0] == ".git":
        return None
    return p[:4096]


def _sha(v: Any) -> str | None:
    s = str(v or "").strip().lower()
    return s if SHA_RE.match(s) else None


def same_commit(a: str | None, b: str | None) -> bool:
    return bool(a and b) and (a.startswith(b) or b.startswith(a))  # type: ignore[union-attr]


def _int(v: Any) -> int | None:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n


class _Warn:
    def __init__(self) -> None:
        self.items: list[str] = []

    def __call__(self, where: str, msg: str) -> None:
        if len(self.items) < 200:
            self.items.append(f"{where}: {msg}")


# ---------------------------------------------------------------------- evidence items

def _evidence_kind(e: dict[str, Any]) -> str:
    k = str(e.get("kind") or e.get("type") or "").strip().lower()
    if k in ("source", "spec", "runtime", "test"):
        return k
    if k in ("specification", "doc", "clause"):
        return "spec"
    if k in ("trace", "artifact", "experiment", "log"):
        return "runtime"
    if e.get("clause") or (e.get("name") and e.get("version")):
        return "spec"
    if e.get("command") or e.get("artifact"):
        return "test" if e.get("ran") is not None or e.get("test") else "runtime"
    return "source"


def _reuse(e: dict[str, Any], where: str, warn: _Warn) -> dict[str, Any] | None:
    r = e.get("reused") or e.get("reused_from")
    if not r:
        return None
    if not isinstance(r, dict):
        r = {"from": r}
    reason = _text(r.get("reason") or e.get("reuse_reason"), 500)
    if not reason:
        warn(where, "reused evidence without a reason why it still applies: not marked as reused")
        return None
    return {"from": _text(r.get("from") or r.get("source") or "handoff", 100), "commit": _sha(r.get("commit")), "reason": reason}


def validate_evidence(raw: Any, where: str, warn: _Warn, default_commit: str | None) -> dict[str, Any] | None:
    """One evidence item, normalized; None when it cannot be inspected (the claim it supports stays, weaker)."""
    if not isinstance(raw, dict):
        warn(where, "evidence is not an object: dropped")
        return None
    e = raw
    kind = _evidence_kind(e)
    label = _text(e.get("label"), 80)
    supports = _text(e.get("supports") or e.get("note") or e.get("explains"), 600)
    out: dict[str, Any] = {"kind": kind, "label": label, "supports": supports}
    reuse = _reuse(e, where, warn)
    if reuse:
        out["reused"] = reuse

    def location() -> bool:
        path = clean_path(e.get("path") or e.get("file"))
        start = _int(e.get("start_line") or e.get("line") or e.get("start"))
        end = _int(e.get("end_line") or e.get("end")) or start
        commit = _sha(e.get("commit") or e.get("sha") or e.get("revision"))
        if not any((e.get("path"), e.get("file"), start)):
            return False
        if path is None:
            warn(where, f"invalid repository-relative path {str(e.get('path') or e.get('file'))[:80]!r}: dropped")
            return False
        if start is None or start < 1 or end is None or end < start:
            warn(where, f"{path}: invalid line range ({e.get('start_line')}–{e.get('end_line')}): lines are one-based and inclusive")
            return False
        if end - start >= MAX_SNIPPET_LINES:
            warn(where, f"{path}: range longer than {MAX_SNIPPET_LINES} lines, shortened")
            end = start + MAX_SNIPPET_LINES - 1
        if commit is None:
            if not default_commit:
                warn(where, f"{path}: no commit SHA")
                return False
            if e.get("commit") or e.get("sha"):
                warn(where, f"{path}: {str(e.get('commit') or e.get('sha'))[:40]!r} is not a commit SHA; the target commit is used")
            commit = default_commit
        out.update(path=path, start_line=start, end_line=end, commit=commit)
        return True

    if kind == "source":
        if not location():
            if "path" not in out:
                warn(where, "source reference without a valid path, lines and commit: dropped")
            return None
        out["label"] = label or Path(out["path"]).name
        return out
    if kind == "spec":
        out.update(name=_text(e.get("name") or e.get("spec") or e.get("specification"), 200),
                   version=_text(e.get("version"), 80), clause=_text(e.get("clause") or e.get("section"), 300),
                   url=_safe_url(e.get("url") or e.get("link")), prohibits=bool(e.get("prohibits")))
        location()
        if not (out["name"] or out.get("path") or out["url"]):
            warn(where, "specification reference without a name, link or path: dropped")
            return None
        out["label"] = label or out["clause"] or out["name"] or "Specification"
        return out
    # runtime / test: inspectable only with a rerun command or an accessible artifact
    command = _text(e.get("command") or e.get("rerun"), 2000)
    artifact = _text(e.get("artifact") or e.get("url"), 1000)
    if not command and not artifact:
        warn(where, f"{kind} evidence without a rerun command or an artifact: dropped")
        return None
    out.update(command=command, artifact=artifact, artifact_url=_safe_url(artifact),
               environment=_text(e.get("environment") or e.get("env"), 1000), inputs=_text(e.get("inputs"), 1000),
               result=_text(e.get("result") or e.get("observed") or e.get("outcome"), 2000),
               commit=_sha(e.get("commit")) or default_commit)
    if kind == "test":
        out["name"] = _text(e.get("name") or e.get("test"), 300)
        out["ran"] = bool(e.get("ran"))
        out["expected"] = _text(e.get("expected"), 500)
        if out["ran"] and not out["result"]:
            warn(where, f"test {out['name'] or command[:60]!r} marked as run without its result: treated as not run")
            out["ran"] = False
    else:
        out["observed"] = bool(out["result"])
    out["label"] = label or (out.get("name") or ("Test" if kind == "test" else "Runtime"))
    location()
    return out


def _safe_url(v: Any) -> str | None:
    s = str(v or "").strip()
    return s[:1000] if re.match(r"^https?://", s) else None


def runtime_observed(ev: list[dict[str, Any]]) -> bool:
    """Whether the evidence includes a runtime result that was actually obtained."""
    return any((e["kind"] == "runtime" and e.get("observed")) or (e["kind"] == "test" and e.get("ran")) for e in ev)


# ---------------------------------------------------------------------- claims / steps

def validate_claim(raw: Any, where: str, warn: _Warn, default_commit: str | None, index: int) -> dict[str, Any] | None:
    if isinstance(raw, str):
        raw = {"text": raw}
    if not isinstance(raw, dict):
        warn(where, "not an object: dropped")
        return None
    text = _text(raw.get("text") or raw.get("claim") or raw.get("summary"), 1000)
    if not text:
        warn(where, "no text: dropped")
        return None
    sid = _text(raw.get("id"), 60) or f"s{index + 1}"
    claim = str(raw.get("claim") if raw.get("claim") in CLAIMS else raw.get("claim_type") or "static").lower()
    claim = claim if claim in CLAIMS else "static"
    status = _status(raw.get("status"))
    evs = raw.get("evidence") or raw.get("refs") or []
    if isinstance(evs, dict):
        evs = [evs]
    if not isinstance(evs, list):
        evs = []
    if len(evs) > MAX_EVIDENCE:
        warn(where, f"more than {MAX_EVIDENCE} evidence items: the rest dropped")
    evidence = [x for x in (validate_evidence(e, f"{where} evidence {i + 1}", warn, default_commit) for i, e in enumerate(evs[:MAX_EVIDENCE])) if x]
    if status == "observed" and not evidence:
        warn(where, "observed without inspectable evidence: needs verification")
        status = "unverified"
    if status == "observed" and claim == "runtime_outcome" and not runtime_observed(evidence):
        warn(where, "an observed runtime result needs runtime evidence (a test that ran or a trace with its result): needs verification")
        status = "unverified"
    out = {"id": sid, "text": text, "status": status, "claim": claim, "evidence": evidence}
    note = _text(raw.get("note"), 600)
    if note:
        out["note"] = note
    return out


def _claims(raw: Any, where: str, warn: _Warn, commit: str | None, limit: int = MAX_STEPS) -> list[dict[str, Any]]:
    if isinstance(raw, (str, dict)):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for i, x in enumerate(raw[:limit]):
        c = validate_claim(x, f"{where} {i + 1}", warn, commit, i)
        if c is None:
            continue
        if c["id"] in seen:
            c["id"] = f"{c['id']}-{i + 1}"
        seen.add(c["id"])
        out.append(c)
    return out


# ---------------------------------------------------------------------- contract mapping

def validate_mapping(raw: Any, where: str, warn: _Warn, commit: str | None) -> dict[str, Any] | None:
    """Code call → specification concept at the boundary → conclusion under the clause."""
    if not isinstance(raw, dict):
        return None
    spec_raw = raw.get("spec") or raw.get("specification") or {}
    if isinstance(spec_raw, str):
        spec_raw = {"name": spec_raw}
    spec = {"name": _text(spec_raw.get("name"), 200), "version": _text(spec_raw.get("version"), 80),
            "clause": _text(spec_raw.get("clause") or spec_raw.get("section"), 300), "url": _safe_url(spec_raw.get("url") or spec_raw.get("link")),
            "prohibits": bool(spec_raw.get("prohibits") if "prohibits" in spec_raw else raw.get("prohibits"))}
    ref = spec_raw.get("ref") or spec_raw.get("evidence")
    spec_ev = []
    for i, e in enumerate((ref if isinstance(ref, list) else [ref]) if ref else []):
        if isinstance(e, dict):
            e = {"kind": "spec", "name": spec["name"], "version": spec["version"], "clause": spec["clause"], **e}
        v = validate_evidence(e, f"{where} specification ref {i + 1}", warn, commit)
        if v:
            spec_ev.append(v)
    entries = []
    for i, x in enumerate((raw.get("entries") or raw.get("mapping") or [])[:20] if isinstance(raw.get("entries") or raw.get("mapping"), list) else []):
        if not isinstance(x, dict):
            continue
        ew = f"{where} entry {i + 1}"
        value = x.get("value")
        known = value not in (None, "", "unknown", "?")
        evs = x.get("evidence") or []
        ev = [v for v in (validate_evidence(e, f"{ew} evidence {j + 1}", warn, commit) for j, e in enumerate(evs[:MAX_EVIDENCE] if isinstance(evs, list) else [])) if v]
        st = _status(x.get("status"))
        if not known and st != "unverified":
            warn(ew, "the boundary value is unknown: needs verification")
            st = "unverified"
        if st == "observed" and not ev:
            warn(ew, "observed mapping without source evidence: needs verification")
            st = "unverified"
        entries.append({"field": _text(x.get("field") or x.get("boundary_field"), 200), "value": _text(value, 300) if known else None,
                        "spec_term": _text(x.get("spec_term") or x.get("term"), 300), "evidence": ev, "status": st})
    claimed = str(raw.get("conclusion") or "").strip().lower().replace(" ", "_")
    claimed = claimed if claimed in CONCLUSIONS else None
    # the conclusion the evidence allows
    if not entries or any(e["status"] == "unverified" or e["value"] is None for e in entries):
        conclusion = "mapping_needs_verification"
    elif not (spec["name"] and spec["version"] and (spec["clause"] or spec["url"])) or _status(raw.get("clause_status"), "observed") == "unverified":
        conclusion = "clause_needs_confirmation"
    elif claimed == "violation" and not spec["prohibits"]:
        conclusion = "clause_needs_confirmation"
        warn(where, "a violation needs a clause that explicitly prohibits the call (spec.prohibits): clause needs confirmation")
    else:
        conclusion = claimed or ("violation" if spec["prohibits"] else "allowed")
    if claimed and claimed != conclusion and not (claimed == "violation" and conclusion == "clause_needs_confirmation" and not spec["prohibits"]):
        warn(where, f"conclusion {claimed} is not supported by the evidence: {conclusion}")
    out = {"api": _text(raw.get("api") or raw.get("boundary"), 200), "call": _text(raw.get("call") or raw.get("code_call"), 300),
           "combination": _text(raw.get("combination"), 300), "spec": spec, "spec_evidence": spec_ev,
           "applies": _text(raw.get("applies") or raw.get("explanation"), 600), "entries": entries, "conclusion": conclusion,
           "observed_behavior": _text(raw.get("observed_behavior"), 600)}
    return out


def _dependencies(raw: Any, where: str, warn: _Warn, commit: str | None) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out = []
    for i, x in enumerate(raw[:20]):
        if isinstance(x, str):
            x = {"name": x}
        if not isinstance(x, dict):
            continue
        dw = f"{where} {i + 1}"
        ev = [v for v in (validate_evidence(e, f"{dw} evidence {j + 1}", warn, commit) for j, e in enumerate((x.get("evidence") or [])[:MAX_EVIDENCE] if isinstance(x.get("evidence"), list) else [])) if v]
        st = _status(x.get("status"))
        if st == "observed" and not ev:
            st = "unverified"
            warn(dw, "observed without evidence: needs verification")
        finding = str(x.get("finding") or x.get("gap") or "").strip().lower().replace(" ", "_")
        out.append({"name": _text(x.get("name") or x.get("dependency"), 200), "kind": "external" if str(x.get("kind") or "").lower() == "external" else "internal",
                    "relies_on": _text(x.get("relies_on") or x.get("semantics"), 600), "contract": _text(x.get("contract") or x.get("source"), 600),
                    "version": _text(x.get("version"), 80), "assumption": _text(x.get("assumption"), 600),
                    "enforced_by": _text(x.get("enforced_by"), 600),
                    "finding": finding if finding in ("contract_gap", "contract_violation", "ok") else None,
                    "impact": _text(x.get("impact"), 600), "status": st, "evidence": ev})
    return out


def _coverage(raw: Any) -> dict[str, list[str]]:
    if isinstance(raw, (list, str)):
        return {"examined": _texts(raw), "gaps": []}
    if not isinstance(raw, dict):
        return {"examined": [], "gaps": []}
    return {"examined": _texts(raw.get("examined") or raw.get("entry_points") or raw.get("covered")),
            "gaps": _texts(raw.get("gaps") or raw.get("not_covered"))}


# ---------------------------------------------------------------------- findings / review

def _finding_id(raw: dict[str, Any], summary: str) -> str:
    fid = re.sub(r"[^A-Za-z0-9_.:-]", "-", _text(raw.get("id"), 60)).strip("-")
    return fid or "F-" + hashlib.sha1(summary.encode()).hexdigest()[:8]


BLOCKER_NEEDS_EVIDENCE = ("a Block merge finding is resolved only with evidence at the reviewed commit (a static argument is not "
                          "enough): stays open")


def validate_finding(raw: Any, where: str, warn: _Warn, commit: str | None) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        warn(where, "not an object: dropped")
        return None
    summary = _text(raw.get("summary") or raw.get("title"), 600)
    if not summary:
        warn(where, "no summary: dropped")
        return None
    fid = _finding_id(raw, summary)
    if not raw.get("id"):
        warn(where, f"no stable id: {fid} (from the summary)")
    w = f"finding {fid}"
    if len(re.findall(r"[.!?](?:\s|$)", summary)) > 1:
        warn(w, "the summary should be one sentence")
    steps = _claims(raw.get("steps") or [], f"{w} step", warn, commit)
    status = _status(raw.get("status"))
    if steps:
        floor = weakest([s["status"] for s in steps])
        if STATUS_RANK[status] > STATUS_RANK[floor]:
            warn(w, f"{status} but a decisive step is {floor}: {floor}")
            status = floor
    elif status != "unverified" and not raw.get("evidence"):
        warn(w, "no steps or evidence: needs verification")
        status = "unverified"
    evidence = [v for v in (validate_evidence(e, f"{w} evidence {i + 1}", warn, commit) for i, e in enumerate((raw.get("evidence") or [])[:MAX_EVIDENCE] if isinstance(raw.get("evidence"), list) else [])) if v]
    action = _action(raw.get("action") or raw.get("recommendation") or raw.get("review_action"))
    if action is None:
        warn(w, f"recommended action {str(raw.get('action'))[:40]!r} is not one of {', '.join(ACTIONS)}: verify_before_merge")
        action = "verify_before_merge"
    vraw = raw.get("verify") or raw.get("verification") or {}
    if isinstance(vraw, str):
        vraw = {"check": vraw}
    verify = {"check": _text(vraw.get("check") or vraw.get("what"), 600), "would_change": _text(vraw.get("would_change") or vraw.get("result"), 600)} if isinstance(vraw, dict) else {"check": "", "would_change": ""}
    if action == "verify_before_merge" and not verify["check"]:
        warn(w, "verify before merge without saying what to check")
    fraw = raw.get("fix") or raw.get("fixes") or raw.get("remedy") or {}
    if isinstance(fraw, (str, list)):
        fraw = {"options": fraw}
    fix = {"options": _texts(fraw.get("options") or fraw.get("fixes"), 4), "constraints": _texts(fraw.get("constraints") or fraw.get("pitfalls"), 4)} \
        if isinstance(fraw, dict) else {"options": [], "constraints": []}
    if action == "block_merge" and not fix["options"]:
        warn(w, "block merge without a concrete fix")
    out: dict[str, Any] = {
        "id": fid, "summary": summary, "status": status, "action": action, "conditions": _texts(raw.get("conditions") or raw.get("decisive_conditions"), 8),
        "verify": verify, "fix": fix, "steps": steps, "evidence": evidence, "state": "open",
        "dependencies": _dependencies(raw.get("dependencies") or raw.get("key_dependencies"), f"{w} dependency", warn, commit),
        "coverage": _coverage(raw.get("coverage")), "change_note": _text(raw.get("change_note") or raw.get("change"), 600),
    }
    if raw.get("contract") or raw.get("contract_mapping"):
        m = validate_mapping(raw.get("contract") or raw.get("contract_mapping"), f"{w} contract mapping", warn, commit)
        if m:
            out["contract"] = m
            if m["conclusion"] != "violation" and action == "block_merge":
                warn(w, f"block merge on a contract finding whose conclusion is {m['conclusion']}: verify before merge")
                out["action"] = "verify_before_merge"
                if not verify["check"]:
                    out["verify"]["check"] = "Confirm the values at the API boundary and the applicable clause."
    state = str(raw.get("state") or "").strip().lower()
    if state == "resolved" or raw.get("resolution"):
        res = raw.get("resolution") if isinstance(raw.get("resolution"), dict) else {}
        argument = _text(res.get("argument") or res.get("reason"), 1000)
        rcommit = _sha(res.get("commit")) or commit
        rev = [v for v in (validate_evidence(e, f"{w} resolution evidence {i + 1}", warn, rcommit) for i, e in enumerate((res.get("evidence") or [])[:MAX_EVIDENCE] if isinstance(res.get("evidence"), list) else [])) if v]
        stale = [e for e in rev if e.get("commit") and commit and not same_commit(e["commit"], commit) and not e.get("reused")]
        if stale:
            warn(w, "resolution evidence from another revision does not show the current one: ignored")
            rev = [e for e in rev if e not in stale]
        if not same_commit(rcommit, commit):
            warn(w, "the resolution is not for the reviewed commit: stays open")
        elif rev or (len(argument) >= 20 and out.get("action") != "block_merge"):
            out["state"] = "resolved"
            out["resolution"] = {"argument": argument, "commit": rcommit, "evidence": rev,
                                 "basis": "evidence" if rev else "static argument",
                                 "covers": _texts(res.get("covers") or res.get("rechecked"), 12),
                                 "test": _text(res.get("test") or res.get("tested_by"), 400)}
        elif len(argument) >= 20:
            warn(w, BLOCKER_NEEDS_EVIDENCE)
        else:
            warn(w, "marked resolved without evidence or a clear static argument for the current revision: stays open")
    return out


def validate_review(raw: Any, *, pr: str | None = None, target_commit: str | None = None) -> tuple[dict[str, Any], list[str]]:
    """The normalized review (findings) and what had to be corrected. Raises ApiError when it is no review at all."""
    warn = _Warn()
    if isinstance(raw, list):  # the legacy contract: a list of line comments only
        return {"schema_version": SCHEMA_VERSION, "pr": pr, "target_commit": target_commit, "findings": [], "summary": "", "legacy": True}, []
    if not isinstance(raw, dict):
        raise ApiError(400, "INVALID_REVIEW", "a review is a JSON object")
    raw = _snakify(raw)
    ver = _int(raw.get("schema_version"))
    if ver is None:
        warn("review", f"no schema_version: {SCHEMA_VERSION} assumed")
    elif ver > SCHEMA_VERSION:
        warn("review", f"schema_version {ver} is newer than {SCHEMA_VERSION}: read as {SCHEMA_VERSION}")
    commit = _sha(raw.get("target_commit"))
    if target_commit and commit and not same_commit(commit, target_commit):
        warn("review", f"target_commit {commit[:12]} is not the reviewed head {target_commit[:12]}: the reviewed head is used")
        commit = target_commit
    commit = commit or target_commit
    if not commit:
        raise ApiError(400, "INVALID_REVIEW", "target_commit (the reviewed commit SHA) is required")
    rpr = _text(raw.get("pr"), 200)
    if pr and rpr and rpr.lower().lstrip("#") not in (pr.lower(), pr.split("#")[-1]):
        warn("review", f"pr {rpr!r} is not {pr}: {pr} is used")
    findings = []
    seen: set[str] = set()
    items = raw.get("findings") or []
    if not isinstance(items, list):
        items = []
        warn("review", "findings is not a list")
    for i, f in enumerate(items[:MAX_FINDINGS]):
        v = validate_finding(f, f"finding {i + 1}", warn, commit)
        if v is None:
            continue
        if v["id"] in seen:
            warn(f"finding {v['id']}", "duplicate id: renamed")
            v["id"] = f"{v['id']}-{i + 1}"
        seen.add(v["id"])
        findings.append(v)
    out = {"schema_version": SCHEMA_VERSION, "pr": pr or rpr, "target_commit": commit, "summary": _text(raw.get("summary"), 2000),
           "previous_round": _text(raw.get("previous_round"), 40) or None, "findings": findings}
    return out, warn.items


def validate_handoff(raw: Any, *, pr: str | None = None) -> tuple[dict[str, Any], list[str]]:
    warn = _Warn()
    if not isinstance(raw, dict):
        raise ApiError(400, "INVALID_HANDOFF", "a handoff is a JSON object")
    raw = _snakify(raw)
    if _int(raw.get("schema_version")) is None:
        warn("handoff", f"no schema_version: {SCHEMA_VERSION} assumed")
    target = raw.get("target_commit")
    commit = _sha(target)
    if target and not commit and str(target).strip().upper() not in ("WORKTREE", "HEAD", "PENDING"):
        warn("handoff", f"target_commit {str(target)[:40]!r} is not a commit SHA")
    claims = _claims(raw.get("claims") or raw.get("evidence") or raw.get("evidence_references") or [], "claim", warn, commit)
    changes = _claims(raw.get("behavior_changes") or raw.get("changes") or [], "behavior change", warn, commit)
    unverified = _texts(raw.get("unverified_scope") or raw.get("unverified"), 40)
    # whatever the agent did not verify is listed as unverified scope
    for c in [*changes, *claims]:
        if c["status"] == "unverified" and c["text"] not in unverified:
            unverified.append(c["text"])
    out = {"schema_version": SCHEMA_VERSION, "pr": pr or _text(raw.get("pr"), 200) or None, "target_commit": commit,
           "summary": _text(raw.get("summary"), 2000), "behavior_changes": changes,
           "key_dependencies": _dependencies(raw.get("key_dependencies") or raw.get("dependencies"), "dependency", warn, commit),
           "claims": claims, "coverage": _coverage(raw.get("coverage")), "unverified_scope": unverified,
           "verification": _claims(raw.get("verification") or raw.get("verification_results") or [], "verification", warn, commit),
           "contract_updates": _texts(raw.get("contract_updates"), 20)}
    if not (changes or claims):
        warn("handoff", "no behavior changes or claims")
    return out, warn.items


def parse_block(text: str, tag: str) -> tuple[Any, str | None]:
    blocks = re.findall(r"```" + re.escape(tag) + r"[ \t]*\n(.*?)\n```", text or "", re.S)
    if not blocks:
        return None, f"the answer has no {tag} block"
    try:
        return json.loads(blocks[-1]), None
    except ValueError as exc:
        return None, f"the {tag} block is not valid JSON ({exc})"


# ---------------------------------------------------------------------- review rounds

def _rounds_key(repo: str, number: int) -> str:
    return f"evidence_rounds:{repo}#{number}".lower()


def _handoffs_key(repo: str) -> str:
    return f"evidence_handoffs:{repo}".lower()


def rounds_of(ctx: AppContext, repo: str, number: int) -> list[dict[str, Any]]:
    v = kv_get(ctx, _rounds_key(repo, number), [])
    return v if isinstance(v, list) else []


def _judgment(f: dict[str, Any]) -> dict[str, Any]:
    return {"state": f.get("state"), "action": f.get("action"), "status": f.get("status")}


def resolution_against(f: dict[str, Any], before: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """A finding resolved in this round, against its open version: it keeps describing the problem (the summary and
    the causal steps it was resolved from), and its resolution lists the earlier steps it did not recheck."""
    res = dict(f.get("resolution") or {})
    if before.get("summary") and before["summary"] != f.get("summary"):
        res.setdefault("note", f.get("summary"))
        f = {**f, "summary": before["summary"]}
    old = [s for s in before.get("steps") or [] if s.get("id")]
    if old:
        covers = {str(c).strip().lower() for c in res.get("covers") or []}
        res["unchecked"] = [{"id": s["id"], "text": s.get("text") or ""} for s in old if s["id"].lower() not in covers]
        f = {**f, "resolved_steps": old}
    f = {**f, "resolution": res}
    if res.get("unchecked") and before.get("action") == "block_merge":
        ids = ", ".join(s["id"] for s in res["unchecked"])
        return f, f"finding {f['id']}: resolved without rechecking step(s) {ids} of the blocker"
    return f, None


def add_round(ctx: AppContext, repo: str, number: int, review: dict[str, Any], warnings: list[str], *,
              source: str, job_id: str | None = None, handoff_commit: str | None = None) -> dict[str, Any]:
    """Store a review round. Findings keep their ids across rounds: new / resolved / changed are worked out against
    the earlier rounds, and open findings the round did not mention are carried over as outstanding (with the
    revision their evidence is pinned to)."""
    rounds = rounds_of(ctx, repo, number)
    last: dict[str, dict[str, Any]] = {}  # finding id → its latest version in an earlier round
    for r in rounds:
        for f in r["findings"]:
            last[f["id"]] = {**f, "_round": f.get("carried_from") or r["id"]}
    prev = rounds[-1] if rounds else None
    changes: dict[str, list[Any]] = {"new": [], "resolved": [], "changed": [], "unchanged": [], "outstanding": [], "reopened": []}
    findings = []
    for f in review["findings"]:
        before = last.get(f["id"])
        f = {**f, "first_round": (before or {}).get("first_round") or None}
        if (f["state"] == "resolved" and (f.get("resolution") or {}).get("basis") == "static argument"
                and (before or {}).get("action") == "block_merge"):  # a blocker stays open on a static argument, even downgraded
            f = {**{k: v for k, v in f.items() if k != "resolution"}, "state": "open"}
            warnings = [*warnings, f"finding {f['id']}: {BLOCKER_NEEDS_EVIDENCE} (it was Block merge)"]
        if before is None:
            changes["new"].append(f["id"])
        elif f["state"] == "resolved" and before.get("state") != "resolved":
            changes["resolved"].append(f["id"])
            f["was"] = _judgment(before)
            f, note = resolution_against(f, before)
            if note:
                warnings = [*warnings, note]
        elif f["state"] != "resolved" and before.get("state") == "resolved":
            changes["reopened"].append(f["id"])
            f["was"] = _judgment(before)
        elif _judgment(before) != _judgment(f) or before.get("summary") != f["summary"]:
            changes["changed"].append(f["id"])
            f["was"] = {**_judgment(before), "summary": before.get("summary") if before.get("summary") != f["summary"] else None}
        else:
            changes["unchanged"].append(f["id"])
        findings.append(f)
    mentioned = {f["id"] for f in findings}
    if prev is not None:
        for f in prev["findings"]:
            if f["id"] in mentioned or f.get("state") == "resolved":
                continue
            carried = {k: v for k, v in f.items() if k not in ("was",)}
            carried.update(carried=True, carried_from=f.get("carried_from") or prev["id"],
                           carried_commit=f.get("carried_commit") or prev["target_commit"])
            findings.append(carried)
            changes["outstanding"].append(f["id"])
    rid = f"R{(int(rounds[-1]['id'][1:]) + 1) if rounds else 1}"
    for f in findings:
        if not f.get("first_round"):
            f["first_round"] = rid
    rnd = {"id": rid, "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "target_commit": review["target_commit"],
           "previous_round": prev["id"] if prev else None, "previous_commit": prev["target_commit"] if prev else None,
           "summary": review.get("summary") or "", "findings": findings, "changes": changes, "warnings": warnings[:100],
           "source": source, "job_id": job_id, "handoff_commit": handoff_commit}
    rounds.append(rnd)
    kv_put(ctx, _rounds_key(repo, number), rounds[-MAX_ROUNDS:])
    return rnd


# ---------------------------------------------------------------------- handoffs

def handoffs_of(ctx: AppContext, repo: str) -> dict[str, dict[str, Any]]:
    v = kv_get(ctx, _handoffs_key(repo), {})
    return v if isinstance(v, dict) else {}


def store_handoff(ctx: AppContext, repo: str, commit: str, handoff: dict[str, Any], warnings: list[str], *,
                  source: str, pr_number: int | None = None, tree_matches: bool | None = None) -> dict[str, Any]:
    allh = handoffs_of(ctx, repo)
    rec = {"commit": commit, "pr_number": pr_number, "received_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "source": source, "tree_matches": tree_matches, "warnings": warnings[:100], "handoff": {**handoff, "target_commit": commit}}
    allh[commit] = rec
    if len(allh) > MAX_HANDOFFS:
        for k in sorted(allh, key=lambda k: allh[k]["received_at"])[: len(allh) - MAX_HANDOFFS]:
            del allh[k]
    kv_put(ctx, _handoffs_key(repo), allh)
    return rec


def handoff_for(ctx: AppContext, repo: str, commit: str | None) -> dict[str, Any] | None:
    if not commit:
        return None
    for k, v in handoffs_of(ctx, repo).items():
        if same_commit(k, commit):
            return v
    return None


def pr_handoffs(ctx: AppContext, repo: str, number: int, head: str | None) -> list[dict[str, Any]]:
    out = [v for k, v in handoffs_of(ctx, repo).items() if v.get("pr_number") == number or same_commit(k, head)]
    return sorted(out, key=lambda v: v["received_at"])


def _pending_key(dev_id: str) -> str:
    return f"evidence_pending:{dev_id}"


async def worktree_tree(t: Any, wt: str) -> str | None:
    """The tree the worktree would commit as (tracked and untracked files), without touching the real index."""
    script = ('idx=$(mktemp) || exit 1; gi=$(git rev-parse --git-path index); [ -f "$gi" ] && cp "$gi" "$idx"; '
              'GIT_INDEX_FILE="$idx" git add -A >/dev/null 2>&1 && GIT_INDEX_FILE="$idx" git write-tree; rc=$?; rm -f "$idx"; exit $rc')
    rc, out, _ = await t.run(["sh", "-c", script], cwd=wt, timeout=120)
    return out.strip() if rc == 0 and re.fullmatch(r"[0-9a-f]{40}", out.strip()) else None


async def capture_dev_handoff(ctx: AppContext, dev_id: str, text: str) -> dict[str, Any] | None:
    """A PR Development turn ended: its waw-handoff block (if any) is bound to the commit it names, or kept until the
    next commit made from the app (with the worktree tree it described)."""
    from .development.service import DevService

    raw, problem = parse_block(text, HANDOFF_BLOCK)
    if raw is None:
        return None if problem and "no " + HANDOFF_BLOCK in problem else {"problem": problem}
    svc = DevService(ctx)
    row = svc.get(dev_id)
    pr = f"{row.github_repo}#{row.pr_number}" if row.github_repo and row.pr_number else None
    try:
        handoff, warnings = validate_handoff(raw, pr=pr)
    except ApiError as exc:
        return {"problem": exc.message}
    t = svc.target(row)
    wt = row.worktree_path
    commit = handoff["target_commit"]
    if commit:
        rc, out, _ = await t.git(wt, ["rev-parse", "--verify", "--quiet", "--end-of-options", f"{commit}^{{commit}}"])
        if rc != 0:
            warnings.append(f"handoff: target_commit {commit[:12]} is not a commit of the worktree: bound to the next commit")
            commit = None
        else:
            commit = out.strip()
    if commit and row.github_repo:
        rec = store_handoff(ctx, row.github_repo, commit, handoff, warnings, source=f"dev:{dev_id}", pr_number=row.pr_number)
        return {"state": "bound", "commit": commit, "warnings": rec["warnings"]}
    tree = await worktree_tree(t, wt)
    _, head, _ = await t.git(wt, ["rev-parse", "HEAD"])
    kv_put(ctx, _pending_key(dev_id), {"handoff": handoff, "warnings": warnings, "tree": tree, "head": head.strip() or None,
                                       "captured_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    return {"state": "pending", "tree": tree, "warnings": warnings}


async def bind_pending_handoff(ctx: AppContext, dev_id: str, t: Any, wt: str, repo: str | None, pr_number: int | None) -> dict[str, Any] | None:
    """After a commit made from the app: the pending handoff becomes the commit's (tree_matches says whether the
    commit holds exactly the worktree the handoff described)."""
    pending = kv_get(ctx, _pending_key(dev_id), None)
    if not isinstance(pending, dict) or not repo:
        return None
    rc, sha, _ = await t.git(wt, ["rev-parse", "HEAD"])
    if rc != 0:
        return None
    sha = sha.strip()
    _, tree, _ = await t.git(wt, ["rev-parse", f"{sha}^{{tree}}"])
    matches = bool(pending.get("tree")) and tree.strip() == pending["tree"]
    warnings = list(pending.get("warnings") or [])
    if not matches:
        warnings.append("handoff: the commit does not hold exactly the worktree the handoff described (selected files, or edits "
                        "after the agent's turn): recheck the claims against the commit")
    rec = store_handoff(ctx, repo, sha, pending["handoff"], warnings, source=f"dev:{dev_id}", pr_number=pr_number, tree_matches=matches)
    kv_put(ctx, _pending_key(dev_id), None)
    return {"commit": sha, "tree_matches": matches, "warnings": rec["warnings"]}


def pending_handoff(ctx: AppContext, dev_id: str) -> dict[str, Any] | None:
    v = kv_get(ctx, _pending_key(dev_id), None)
    return v if isinstance(v, dict) else None


# ---------------------------------------------------------------------- prompts

def skill_text() -> str:
    try:
        text = SKILL_PATH.read_text(encoding="utf-8")
    except OSError:
        return ""
    return re.sub(r"^---\s*\n.*?\n---\s*\n", "", text, count=1, flags=re.S).strip()


EVIDENCE_FORMAT = """Evidence items (one per inspectable fact; "supports": one sentence on what it shows):
  source:  {"kind": "source", "label": "Call site", "commit": "<full SHA>", "path": "<repository-relative>", "start_line": 10, "end_line": 12, "supports": "..."}
  spec:    {"kind": "spec", "label": "Clause", "name": "<specification>", "version": "<version>", "clause": "<clause or section>", "url": "<link, optional>", "path"/"commit"/"start_line"/"end_line": "<if the spec is a file in the repository>", "prohibits": true|false, "supports": "..."}
  test:    {"kind": "test", "label": "Rejection test", "name": "<test id>", "command": "<rerun command>", "ran": true|false, "expected": "...", "result": "<observed result, only if it ran>", "environment": "...", "inputs": "...", "supports": "..."}
  runtime: {"kind": "runtime", "label": "Trace", "command": "<rerun command>" or "artifact": "<link or path>", "environment": "...", "inputs": "...", "result": "<observed>", "supports": "..."}
  Reusing evidence from another revision or from the handoff: keep its original "commit" and add "reused": {"from": "handoff", "commit": "<sha>", "reason": "<why it still applies>"}.
Line numbers are one-based and inclusive; the repository is the pull request's. Status of a claim: "observed" | "inferred" | "unverified"."""


def finding_comment(f: dict[str, Any]) -> str:
    """A review comment for a finding, written the way a reviewer would say it: what happens and why it matters, and
    what to check. The action, status, steps and evidence are not part of it; the app shows them next to it (Details)."""
    text = (f.get("summary") or "").strip()
    v = f.get("verify") or {}
    check, change = (v.get("check") or "").strip(), (v.get("would_change") or "").strip()
    if f.get("action") == "verify_before_merge" and check:
        text += f"\n\nCould you check this before merging? {check}" + (f" {change}" if change else "")
    elif f.get("action") == "block_merge":
        text += "\n\nI think this needs a fix before it can be merged."
        opts = (f.get("fix") or {}).get("options") or []
        if len(opts) == 1:
            text += f" {opts[0]}"
        elif opts:
            text += " Either:\n" + "\n".join(f"- {o}" for o in opts)
    cons = (f.get("fix") or {}).get("constraints") or []
    if cons and f.get("action") == "block_merge":
        text += "\n\n" + " ".join(cons)
    elif f.get("action") == "optional_improvement":
        text += "\n\nNot blocking, just something to consider."
    return text


ACTION_TEXT = {"block_merge": "Block merge", "verify_before_merge": "Verify before merge", "optional_improvement": "Optional improvement"}
STATUS_TEXT = {"observed": "Observed", "inferred": "Inferred", "unverified": "Needs verification"}
CONCLUSION_TEXT = {"violation": "Violation", "allowed": "Allowed", "mapping_needs_verification": "Mapping needs verification",
                   "clause_needs_confirmation": "Clause needs confirmation"}


def structured_comment(f: dict[str, Any], commit: str) -> str:
    """The same finding as a structured comment (the other comment style): the action and status, the one-sentence
    finding, its steps, the contract, what to check; the evidence itself stays in the app."""
    head = "Resolved" if f.get("state") == "resolved" else ACTION_TEXT.get(f.get("action") or "", "Verify before merge")
    lines = [f"**{head}** · {STATUS_TEXT.get(f.get('status') or '', 'Needs verification')} — {f.get('summary') or ''}"]
    steps = f.get("steps") or []
    if len(steps) > 1:
        lines.append("")
        lines += [f"{i}. {s.get('text') or ''}" + (f" ({STATUS_TEXT[s['status']]})" if s.get("status") in ("inferred", "unverified") else "")
                  for i, s in enumerate(steps, 1)]
    c = f.get("contract")
    if c:
        spec = c.get("spec") or {}
        ref = " ".join(x for x in (spec.get("name"), spec.get("version"), spec.get("clause")) if x)
        lines += ["", f"Contract: `{c.get('call') or c.get('api') or ''}` → {c.get('combination') or '?'}"
                  + (f" — {ref}" if ref else "") + f": **{CONCLUSION_TEXT.get(c.get('conclusion') or '', '')}**"]
    v = f.get("verify") or {}
    if f.get("action") == "verify_before_merge" and (v.get("check") or v.get("would_change")):
        lines += ["", f"To check: {v.get('check') or '—'}" + (f" (would change the recommendation: {v['would_change']})" if v.get("would_change") else "")]
    fx = f.get("fix") or {}
    if f.get("state") != "resolved" and fx.get("options"):
        lines += ["", "Fix: " + (fx["options"][0] if len(fx["options"]) == 1 else "either " + "; or ".join(fx["options"]))]
        if fx.get("constraints"):
            lines.append("Constraints: " + "; ".join(fx["constraints"]))
    lines += ["", f"<sub>Finding {f.get('id')} at {commit[:12]}</sub>"]
    return "\n".join(lines)


def finding_details(ctx: AppContext, repo: str, number: int) -> dict[str, dict[str, Any]]:
    """Each finding of the PR in its latest round: its judgment (shown beside its comment) and its structured comment."""
    out: dict[str, dict[str, Any]] = {}
    for rnd in rounds_of(ctx, repo, number):
        for f in rnd.get("findings") or []:
            out[f["id"]] = {"info": {"action": f.get("action"), "status": f.get("status"), "state": f.get("state"), "round": rnd.get("id")},
                            "structured": structured_comment(f, f.get("carried_commit") or rnd.get("target_commit") or "")}
    return out


def finding_drafts(rnd: dict[str, Any], linked: set[str]) -> list[dict[str, Any]]:
    """General comment drafts for the round's open findings that no comment of the agent reports (a finding without a
    diff line to comment on) — new, reopened or changed ones only: an unchanged finding was reported before."""
    ch = rnd.get("changes") or {}
    fresh = set(ch.get("new") or []) | set(ch.get("reopened") or []) | set(ch.get("changed") or [])
    out = []
    for f in rnd.get("findings") or []:
        if f["id"] in linked or f.get("carried") or f.get("state") != "open" or (rnd.get("previous_round") and f["id"] not in fresh):
            continue
        out.append({"path": "", "subject": "pr", "side": "RIGHT", "line": 0, "start_side": None, "start_line": None, "line_text": "",
                    "body": finding_comment(f), "severity": None, "category": None, "finding": f["id"],
                    "styles": {"structured": structured_comment(f, rnd["target_commit"])}})
    return out


COMMENT_STYLES_KEY = "comment_styles"
STYLE_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,15}$")
# the comment styles the agent writes besides the default (the review instructions' own style); editable in the app
DEFAULT_COMMENT_STYLES: list[dict[str, str]] = [
    {"id": "conversational", "label": "Conversational", "instruction": "Plain prose the way a careful human reviewer talks, e.g. \"`submit_fast` "
     "sends A and B without C, which FlagLink 1.2 §3.3 doesn't allow; it skips `_harden`, the only place that adds C.\""},
    {"id": "concise", "label": "Concise", "instruction": "One or two short sentences, straight to the point."},
    {"id": "friendly", "label": "Friendly", "instruction": "A soft tone, phrased as suggestions and questions (\"What do you think about…?\", \"Could we…?\")."},
    {"id": "detailed", "label": "Detailed", "instruction": "The reasoning step by step in prose, for an author who doesn't know this code well."},
    {"id": "structured", "label": "Structured", "instruction": "\"**<Block merge | Verify before merge | Optional improvement>** · <Observed | "
     "Inferred | Needs verification> — <the finding in one sentence>\", then the steps as a short numbered list and, for "
     "verify_before_merge, \"To check: …\". The finding id may be named here."},
]


def comment_styles(ctx: AppContext) -> list[dict[str, str]]:
    """The comment styles as you defined them (else the built-in ones); "default" is not among them (it is fixed)."""
    v = kv_get(ctx, COMMENT_STYLES_KEY, None)
    return v if isinstance(v, list) else [dict(x) for x in DEFAULT_COMMENT_STYLES]


DEFAULT_STYLE_KEY = "comment_style_default"


def default_style(ctx: AppContext) -> str | None:
    """Your description of the Default comment style; None: main's (its review instructions, unchanged)."""
    v = kv_get(ctx, DEFAULT_STYLE_KEY, None)
    return v if isinstance(v, str) and v.strip() else None


def style_ids(ctx: AppContext) -> set[str]:
    return {"default", *(x["id"] for x in comment_styles(ctx))}


def validate_styles(raw: Any) -> list[dict[str, str]]:
    if not isinstance(raw, list) or len(raw) > 10:
        raise ApiError(400, "INVALID_STYLES", "styles must be a list of at most 10")
    out: list[dict[str, str]] = []
    for x in raw:
        x = x if isinstance(x, dict) else {}
        label, text = str(x.get("label") or "").strip(), str(x.get("instruction") or "").strip()
        if not label or len(label) > 30:
            raise ApiError(400, "INVALID_STYLES", f"style {len(out) + 1}: a name of 1–30 characters")
        sid = str(x.get("id") or "").strip().lower() or re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-")[:16] or f"style-{len(out) + 1}"
        if not STYLE_ID.match(sid) or sid == "default":
            raise ApiError(400, "INVALID_STYLES", f"style id {sid!r}: letters, digits and '-', at most 16, not 'default'")
        if sid in {o["id"] for o in out}:
            raise ApiError(400, "INVALID_STYLES", f"two styles have the id {sid!r}")
        if not text or len(text) > 800:
            raise ApiError(400, "INVALID_STYLES", f"style {sid!r}: a description of 1–800 characters")
        out.append({"id": sid, "label": label, "instruction": text})
    return out


def comment_style_text(styles: list[dict[str, str]]) -> str:
    """The prompt's COMMENTS part: the default body, the same point in each of your styles, the link to findings."""
    keys = ", ".join(f'"{x["id"]}": "..."' for x in styles)
    lines = ['COMMENTS. Each comment\'s "body" is written exactly as the review instructions above ask (the Default style);',
             "the wording rules below are for the other styles, not for it."]
    if styles:
        lines += ['The user switches among comment styles, so also write the SAME point in each of these styles as "styles":']
        lines += [f'  "{x["id"]}" ({x["label"]}): {x["instruction"]}' for x in styles]
        lines += ["- In these styles: no finding ids, commit hashes or evidence dumps unless a style asks for them: the steps and",
                  "  evidence stay in the finding; the app shows them next to the comment."]
    lines += [
        '- Each comment reports one finding: give its id as "finding": "<id>". Put it on the diff line where the trigger is.',
        "- A finding with no diff line to comment on (a spec clause, code the PR did not change): a general comment",
        '  {"subject": "pr", "finding": "<id>", "body": "...", "styles": {...}} without path or line.',
        "- Every open finding gets a comment; a resolved finding needs none.",
        'Example comment: {"path": "lib/a.py", "side": "RIGHT", "line": 12, "severity": "major", "category": "correctness",',
        '  "finding": "F-x", "body": "..."' + (f', "styles": {{{keys}}}}}' if styles else "}"),
    ]
    return "\n".join(lines)


COMMENT_STYLE = comment_style_text(DEFAULT_COMMENT_STYLES)


def review_format(target_commit: str | None, pr: str, styles: list[dict[str, str]] | None = None) -> str:
    sha = target_commit or "<the PR head commit SHA>"
    return f"""STRUCTURED FINDINGS. Write the {"waw-review"} block as a JSON object (not a bare list):
{{"schema_version": 1, "pr": "{pr}", "target_commit": "{sha}", "summary": "<one paragraph>",
  "findings": [<finding>, ...],
  "comments": [<the line comments described above, each with "finding": "<id>"; see COMMENTS below>]}}
A finding:
{{"id": "<stable id, e.g. F-bypass-ab; reuse the id of the same finding from earlier rounds>",
  "summary": "<ONE sentence: trigger + concrete user-visible consequence>",
  "status": "observed" | "inferred" | "unverified"  (never more certain than its weakest step),
  "action": "block_merge" | "verify_before_merge" | "optional_improvement",
  "conditions": ["<decisive condition, short>", ...],
  "verify": {{"check": "<what to check>", "would_change": "<which result would change the recommendation>"}}  (for verify_before_merge),
  "fix": {{"options": ["<a concrete fix: what to change, where>", ...], "constraints": ["<what a fix must respect, e.g. a value that is silently ignored>", ...]}}  (required for block_merge; useful for the others),
  "steps": [{{"id": "s1", "text": "<one verifiable claim, one sentence>", "status": "...", "claim": "static" | "runtime_outcome" | "root_cause", "evidence": [<evidence>, ...]}}, ...]  (causal order: only the chain that establishes the finding; a possible further consequence you could not check goes in coverage.gaps, not in a step),
  "dependencies": [{{"name": "...", "kind": "internal" | "external", "relies_on": "<semantics the caller relies on>", "contract": "<where it is stated>", "version": "...", "assumption": "<behavior relied on beyond the contract>", "enforced_by": "<type / boundary validation / test>", "finding": "contract_gap" | "contract_violation" | "ok", "impact": "...", "status": "...", "evidence": [...]}}],
  "contract": {{"api": "<dependency API>", "call": "<code call at the boundary>", "combination": "<final fields/flags/order>",
               "spec": {{"name": "...", "version": "...", "clause": "...", "url": "...", "prohibits": true|false, "ref": <spec evidence>}},
               "applies": "<one sentence: how the clause applies to the final combination>",
               "entries": [{{"field": "<boundary field>", "value": "<final value, or null if unknown>", "spec_term": "<specification term>", "status": "...", "evidence": [<source refs, pinned to the commit>]}}],
               "conclusion": "violation" | "allowed" | "mapping_needs_verification" | "clause_needs_confirmation", "observed_behavior": "<acceptance/rejection seen with one implementation version, if any>"}}  (only for API contract findings),
  "coverage": {{"examined": ["<entry points / configurations / revisions you examined>"], "gaps": ["<what could still change the conclusion>"]}},
  "state": "open" | "resolved", "resolution": {{"argument": "<static argument>", "commit": "{sha}", "evidence": [<evidence at this commit>], "covers": ["<ids of the earlier steps / failure modes you rechecked at this commit>"], "test": "<the test that now covers it, or empty if none>"}}  (resolved only with support at this commit; a block_merge finding only with evidence at this commit, after rechecking every failure mode of its earlier steps; keep the summary describing the problem — what fixed it goes in the resolution),
  "change_note": "<what changed since the earlier round, if anything>"}}
{EVIDENCE_FORMAT}
SIBLINGS. When a change looks wrong, check how the sibling implementations of the same thing do it (other backends, devices,
subclasses, the code path it replaced): one that does it right shows the intended contract and usually the fix. Cite it as
source evidence and say what differs.
FIXES. A block_merge comment names the fix (the options and their constraints), not only the problem.
ACTION. Choose it from what the steps establish, not from whether you could run the code: when the code shows a
reachable path to undefined behaviour, memory corruption, a wrong result, or a regression from a clean error to a
crash, that blocks merge even if shown only statically (the consequence you could not run, e.g. "likely a segfault",
goes in coverage.gaps). Use verify_before_merge when a decisive step itself is uncertain.
{COMMENT_STYLE if styles is None else comment_style_text(styles)}"""


def handoff_format(pr: str | None, head: str | None) -> str:
    return f"""HANDOFF. End your answer with a fenced block tagged {HANDOFF_BLOCK} (JSON):
{{"schema_version": 1, "pr": "{pr or '<owner/repo#n or empty>'}", "target_commit": "<the commit SHA holding the changes, or \\"WORKTREE\\" for uncommitted changes (the app binds it to the next commit made from the app)>",
  "summary": "<what changed and why>",
  "behavior_changes": [{{"id": "b1", "text": "<one behavior change>", "status": "...", "evidence": [...]}}],
  "key_dependencies": [<as in a review finding's dependencies>],
  "claims": [{{"id": "c1", "text": "<consequential claim>", "status": "...", "claim": "static" | "runtime_outcome" | "root_cause", "evidence": [...]}}],
  "verification": [{{"id": "v1", "text": "<what you ran and what it showed>", "status": "observed", "claim": "runtime_outcome", "evidence": [<test/runtime evidence with the rerun command, environment, inputs and result>]}}],
  "coverage": {{"examined": ["..."], "gaps": ["..."]}},
  "unverified_scope": ["<every path / configuration you did not verify>"],
  "contract_updates": ["<interface docs / tests updated because the contract changed>"]}}
{EVIDENCE_FORMAT}
The worktree HEAD is {head or 'unknown'}."""


def _brief_finding(f: dict[str, Any]) -> str:
    line = f"- {f['id']} [{f.get('state')}, {f.get('action')}, {f.get('status')}] {f['summary']}"
    if f.get("state") != "resolved":  # the failure modes to recheck before resolving it ("covers")
        line += "".join(f"\n    {st.get('id')}: {(st.get('text') or '')[:300]}" for st in (f.get("steps") or [])[:8])
    return line


def review_context(ctx: AppContext, owner: str, repo: str, number: int, head: str | None) -> str:
    """What an agent review of this PR gets besides the diff: the shared skill, the handoff for the reviewed commit
    (or the latest earlier one), the earlier round's findings (stable ids) and the structured format."""
    full = f"{owner}/{repo}"
    pr = f"{full}#{number}"
    parts = [f"<<<SHARED_SKILL evidence-handoff (Review entry point: §8)\n{skill_text()}\nSHARED_SKILL>>>",
             f"Reviewed commit (the PR head): {head or 'unknown — name the head commit you reviewed'}. Pin every source reference to the commit you read."]
    h = handoff_for(ctx, full, head)
    earlier = [x for x in pr_handoffs(ctx, full, number, head) if x is not h]
    if h is not None:
        note = "" if h.get("tree_matches") is not False else " (bound to the commit after the turn; the commit's content differs from what the agent described: recheck)"
        parts.append(f"IMPLEMENTATION HANDOFF for the reviewed commit {h['commit']}{note}. Check how its evidence relates to the actual "
                     "diff, reuse what still applies (with the reason), and independently check its unverified scope and the paths "
                     "that could overturn its conclusions:\n<<<HANDOFF\n" + json.dumps(h["handoff"], ensure_ascii=False, indent=1)[:40_000] + "\nHANDOFF>>>")
    elif earlier:
        e = earlier[-1]
        parts.append(f"There is no handoff for the reviewed commit. The latest handoff of this PR is for an EARLIER commit {e['commit']}: "
                     "evidence from it applies only where the code it cites did not change — say why when you reuse it:\n<<<HANDOFF\n"
                     + json.dumps(e["handoff"], ensure_ascii=False, indent=1)[:30_000] + "\nHANDOFF>>>")
    else:
        parts.append("There is no implementation handoff for this PR: establish the necessary evidence during the review.")
    rounds = rounds_of(ctx, full, number)
    if rounds:
        last = rounds[-1]
        parts.append(f"EARLIER REVIEW ROUND {last['id']} (at commit {last['target_commit']}). Keep the ids of findings that are the same "
                     "problem; recheck each open one at the new commit (resolved only with support at this commit; a block_merge one only with "
                     "evidence there); a finding you do "
                     "not mention stays outstanding:\n" + "\n".join(_brief_finding(f) for f in last["findings"][:40]))
    parts.append(review_format(head, pr, comment_styles(ctx)))
    return "\n\n".join(parts)


def implementation_context(kind: str, pr: str | None, head: str | None, pending: bool) -> str:
    """The Implementation entry point: the shared skill and the handoff format, for dev turns that change code."""
    head_note = (" A handoff from an earlier turn is waiting for the next commit; a new block replaces it." if pending else "")
    lead = ("Before editing, confirm the intended behavior, the applicable contract (locate it) and the paths the change can "
            "affect; after editing, verify against the contract and hand off." if kind != "handoff" else
            "Write the handoff for the committed changes: inspect `git show` of the target commit, rerun the cheapest checks that "
            "support each consequential claim, and list what you did not verify as unverified scope. Do not change files.")
    return (f"<<<SHARED_SKILL evidence-handoff (Implementation entry point: §7)\n{skill_text()}\nSHARED_SKILL>>>\n\n{lead}{head_note}\n\n"
            + handoff_format(pr, head))


# ---------------------------------------------------------------------- source at a revision

def _gh_error_kind(exc: ApiError) -> str:
    m = (exc.message or "").lower()
    if "not found" in m or "no commit found" in m or "404" in m:
        return "not_found"
    if "forbidden" in m or "403" in m or "resource not accessible" in m or "saml" in m:
        return "denied"
    return "other"


def source_text(ctx: AppContext, repo: str, commit: str, path: str) -> tuple[str, str, str]:
    """(full commit SHA, text, where from) of a file at a commit of the PR's repository: the connected local checkout
    when it has the commit, else GitHub (the server's gh login). Always the cited revision — never a branch."""
    import base64
    import subprocess
    from urllib.parse import quote

    from . import github_cache as gc
    from .github_hub import MAX_EXPAND_BYTES, _rest
    from .local_repos import get_link, git

    link = get_link(ctx, repo)
    if link:
        rc, full, _ = git(link["path"], ["rev-parse", "--verify", "--quiet", "--end-of-options", f"{commit}^{{commit}}"], 20)
        if rc == 0 and full:
            cached = gc.file_get(ctx, repo, full, path)
            if cached is not None:
                return full, cached, "cache"
            try:
                p = subprocess.run(["git", "-C", link["path"], "cat-file", "-p", f"{full}:{path}"], capture_output=True, timeout=60, check=False)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise ApiError(502, "SOURCE_UNAVAILABLE", f"reading {path} failed: {exc}")
            if p.returncode != 0:
                raise ApiError(404, "FILE_NOT_FOUND", f"{path} does not exist at {full[:12]}")
            if len(p.stdout) > MAX_EXPAND_BYTES:
                raise ApiError(413, "FILE_TOO_LARGE", f"{path} is too large to show")
            if b"\0" in p.stdout[:8000]:
                raise ApiError(415, "BINARY_FILE", f"{path} is binary")
            text = p.stdout.decode("utf-8", "replace")
            gc.file_put(ctx, repo, full, path, text)
            return full, text, "local checkout"
    if len(commit) == 40:
        cached = gc.file_get(ctx, repo, commit, path)
        if cached is not None:
            return commit, cached, "cache"
    rest = _rest(ctx)
    try:
        meta = rest("GET", f"repos/{repo}/contents/{quote(path)}?ref={commit}")
    except ApiError as exc:
        kind = _gh_error_kind(exc)
        if kind == "not_found":
            raise ApiError(404, "SOURCE_UNAVAILABLE", f"{path} at {commit[:12]} is not available: the commit or file does not exist in "
                           f"{repo}, or this server's GitHub login has no access to it")
        if kind == "denied":
            raise ApiError(403, "REPO_ACCESS_DENIED", f"this server's GitHub login has no access to {repo}")
        raise
    if isinstance(meta, list):
        raise ApiError(400, "NOT_A_FILE", f"{path} is a folder")
    if not isinstance(meta, dict):
        raise ApiError(404, "FILE_NOT_FOUND", f"{path} not found at {commit[:12]}")
    if (meta.get("size") or 0) > MAX_EXPAND_BYTES:
        raise ApiError(413, "FILE_TOO_LARGE", f"{path} is too large to show")
    raw = meta.get("content") or ""
    if not raw and meta.get("sha"):
        raw = (rest("GET", f"repos/{repo}/git/blobs/{meta['sha']}") or {}).get("content") or ""
    data = base64.b64decode(raw)
    if b"\0" in data[:8000]:
        raise ApiError(415, "BINARY_FILE", f"{path} is binary")
    text = data.decode("utf-8", "replace")
    if len(commit) == 40:
        gc.file_put(ctx, repo, commit, path, text)
    return commit, text, "github"


def snippet(text: str, start: int, end: int, context: int) -> dict[str, Any]:
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    total = len(lines)
    if start > total or end > total:
        raise ApiError(416, "LINES_UNAVAILABLE", f"lines {start}–{end} are not in the file at this revision (it has {total} lines)")
    first = max(1, start - context)
    last = min(total, end + context)
    return {"start_line": start, "end_line": end, "first_line": first, "last_line": last, "total_lines": total,
            "lines": lines[first - 1:last]}


# ---------------------------------------------------------------------- routes

def _owner_deps():
    from .github_hub import require_owner, require_owner_mutating

    return require_owner, require_owner_mutating


_require_owner, _require_owner_mutating = _owner_deps()


def _head_of(ctx: AppContext, owner: str, repo: str, number: int, fetch: bool = False) -> str | None:
    """The PR head commit the app knows (its cached copy; with fetch: from GitHub when there is none)."""
    from .github_hub import _gh_files, _hooks, _pr_cache, fetch_pr

    hit = _pr_cache.get(f"{owner}/{repo}#{number}".lower())
    if hit:
        return hit[1]["pr"].get("head_sha") or None
    if not fetch:
        return None
    try:
        data = fetch_pr(owner, repo, number, _hooks(ctx)[0], ctx.extra.get("gh_pr_files", _gh_files))
    except ApiError:
        return None
    return data["pr"].get("head_sha") or None


def head_for_doc(ctx: AppContext, doc_path: str) -> tuple[str, str, int, str | None] | None:
    """(owner, repo, number, head SHA) of a PR discussion document `.waw-github/<owner>/<repo>/<n>.md`."""
    parts = doc_path.replace("\\", "/").lstrip("/").split("/")
    if len(parts) != 4 or not parts[3].endswith(".md"):
        return None
    try:
        number = int(parts[3].removesuffix(".md"))
    except ValueError:
        return None
    return parts[1], parts[2], number, _head_of(ctx, parts[1], parts[2], number, fetch=True)


class StylesIn(BaseModel):
    styles: list[dict[str, Any]] | None = None
    reset: bool = False  # back to the built-in styles
    default: str | None = None  # your Default style's description; "" (or main's): main's again


@router.get("/github/comment-styles")
def get_comment_styles(auth: tuple[AppContext, str] = Depends(_require_owner)):
    """The comment styles the agent writes besides the default, as you defined them; `builtin` for a reset."""
    from .github_hub import MAIN_COMMENT_STYLE

    mine = default_style(auth[0])
    main = MAIN_COMMENT_STYLE[0].upper() + MAIN_COMMENT_STYLE[1:] + "."
    return {"styles": comment_styles(auth[0]), "builtin": DEFAULT_COMMENT_STYLES, "custom": kv_get(auth[0], COMMENT_STYLES_KEY, None) is not None,
            "default": {"instruction": mine or main, "builtin": main, "custom": mine is not None}}


@router.put("/github/comment-styles")
def put_comment_styles(body: StylesIn, auth: tuple[AppContext, str] = Depends(_require_owner_mutating)):
    """Edit, add, rename or remove comment styles (the next agent review writes them); reset: the built-in ones."""
    from .github_hub import MAIN_COMMENT_STYLE

    ctx, _ = auth
    if body.reset or body.styles is not None:
        kv_put(ctx, COMMENT_STYLES_KEY, None if body.reset else validate_styles(body.styles))
    if body.default is not None:
        d = body.default.strip()
        if len(d) > 800:
            raise ApiError(400, "INVALID_STYLES", "the Default style: a description of at most 800 characters")
        main = d.rstrip(".").lower() == MAIN_COMMENT_STYLE
        kv_put(ctx, DEFAULT_STYLE_KEY, None if not d or main else d)
    return get_comment_styles(auth)


@router.get("/github/pr/{owner}/{repo}/{number}/evidence")
def pr_evidence(owner: str, repo: str, number: int, auth: tuple[AppContext, str] = Depends(_require_owner)):
    """The PR's review rounds (findings with their evidence; the latest last) and its implementation handoffs."""
    from .github_hub import _check_names, import_agent_reviews

    ctx, _ = auth
    _check_names(owner, repo)
    import_agent_reviews(ctx, owner, repo, number)  # a finished agent review becomes its round (once)
    full = f"{owner}/{repo}"
    head = _head_of(ctx, owner, repo, number)
    return {"rounds": rounds_of(ctx, full, number), "handoffs": pr_handoffs(ctx, full, number, head), "head_sha": head,
            "schema_version": SCHEMA_VERSION}


@router.get("/github/pr/{owner}/{repo}/{number}/evidence/source")
async def evidence_source(owner: str, repo: str, number: int, commit: str = Query(..., min_length=7, max_length=40),
                          path: str = Query(..., min_length=1, max_length=4096), start: int = Query(..., ge=1),
                          end: int = Query(..., ge=1), context: int = Query(5, ge=0, le=MAX_CONTEXT),
                          auth: tuple[AppContext, str] = Depends(_require_owner)):
    """Cited lines of a file at a commit of the PR's repository, with `context` lines around them (rendered as text)."""
    from .github_hub import _check_names

    ctx, _ = auth
    _check_names(owner, repo)
    sha = _sha(commit)
    if sha is None:
        raise ApiError(400, "INVALID_COMMIT", "commit must be a hexadecimal commit SHA")
    p = clean_path(path)
    if p is None:
        raise ApiError(400, "INVALID_PATH", "a repository-relative path without '..'")
    if end < start:
        raise ApiError(400, "INVALID_RANGE", "end_line is before start_line")
    if end - start >= MAX_SNIPPET_LINES:
        raise ApiError(400, "INVALID_RANGE", f"at most {MAX_SNIPPET_LINES} cited lines")
    full, text, origin = await asyncio.to_thread(source_text, ctx, f"{owner}/{repo}", sha, p)
    return {"repo": f"{owner}/{repo}", "commit": full, "path": p, "from": origin, **snippet(text, start, end, context)}


class ReviewIn(BaseModel):
    review: Any
    dry_run: bool = False


@router.post("/github/pr/{owner}/{repo}/{number}/evidence/reviews", status_code=201)
def post_review(owner: str, repo: str, number: int, body: ReviewIn, auth: tuple[AppContext, str] = Depends(_require_owner_mutating)):
    """A review written outside the app (an agent in a terminal, CI): validated like the agent review's block and
    stored as the PR's next round. dry_run: only validate."""
    from .github_hub import _check_names

    ctx, _ = auth
    _check_names(owner, repo)
    full = f"{owner}/{repo}"
    head = _head_of(ctx, owner, repo, number)
    review, warnings = validate_review(body.review, pr=f"{full}#{number}", target_commit=None)
    if review.get("legacy"):
        raise ApiError(400, "INVALID_REVIEW", "a review object with findings is expected")
    if body.dry_run:
        return {"review": review, "warnings": warnings}
    h = handoff_for(ctx, full, review["target_commit"])
    rnd = add_round(ctx, full, number, review, warnings, source="api", handoff_commit=h["commit"] if h else None)
    return {"round": rnd, "warnings": warnings, "head_sha": head}


class HandoffIn(BaseModel):
    handoff: Any
    dry_run: bool = False


@router.post("/github/pr/{owner}/{repo}/{number}/evidence/handoffs", status_code=201)
def post_handoff(owner: str, repo: str, number: int, body: HandoffIn, auth: tuple[AppContext, str] = Depends(_require_owner_mutating)):
    """An implementation handoff for a commit of the PR (from an agent outside the app)."""
    from .github_hub import _check_names

    ctx, _ = auth
    _check_names(owner, repo)
    full = f"{owner}/{repo}"
    handoff, warnings = validate_handoff(body.handoff, pr=f"{full}#{number}")
    if not handoff["target_commit"]:
        raise ApiError(400, "INVALID_HANDOFF", "target_commit (a commit SHA) is required")
    if body.dry_run:
        return {"handoff": handoff, "warnings": warnings}
    rec = store_handoff(ctx, full, handoff["target_commit"], handoff, warnings, source="api", pr_number=number)
    return {"handoff": rec, "warnings": warnings}


@router.get("/dev/workspaces/{dev_id}/handoff")
def dev_handoff(dev_id: str, auth: tuple[AppContext, str] = Depends(_require_owner)):
    """The workspace's handoff waiting for a commit, and the handoffs bound to its commits."""
    from .development.service import DevService

    ctx, _ = auth
    row = DevService(ctx).get(dev_id)
    bound = [v for v in handoffs_of(ctx, row.github_repo).values() if v.get("source") == f"dev:{dev_id}"] if row.github_repo else []
    return {"pending": pending_handoff(ctx, dev_id), "bound": sorted(bound, key=lambda v: v["received_at"])}
