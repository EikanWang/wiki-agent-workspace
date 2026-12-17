"""Validate & Improve: the pure parts — target refs, case and criterion validation, deterministic scoring, scores,
regressions and the structural diff of a candidate. No I/O here."""

from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any

from .errors import ApiError

KINDS = ("studio-workflow", "task-force", "workflow")
REF_FIELDS = {"studio-workflow": ("store", "project", "defId"), "task-force": ("store", "project", "forceId"),
              "workflow": ("wfId",)}
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:@-]{0,127}$")
STATUSES = ("completed", "partial", "failed", "blocked", "waiting", "cancelled", "running")
OPS = ("equals", "contains", "exists", "matches", "gte", "lte")
METRICS = ("calls", "tokens", "seconds")
CRITERIA_LIMIT = 20
TITLE_LIMIT = 200
TEXT_LIMIT = 4000
INPUT_LIMIT = 200_000
OBJECTIVE_LIMIT = 16_000  # a task force objective (as force_manager.OBJECTIVE_LIMIT)
DIFF_LIMIT = 200


def bad(message: str, code: str = "bad_request", location: str | None = None, **details: Any) -> ApiError:
    return ApiError(400, code, message, details, location=location)


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
                          .encode("utf-8")).hexdigest()


# ====================================================================== refs
def ref_of(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict) or raw.get("kind") not in KINDS:
        raise bad(f"ref.kind must be one of {', '.join(KINDS)}", location="ref.kind")
    out = {"kind": raw["kind"]}
    for f in REF_FIELDS[raw["kind"]]:
        v = raw.get(f)
        if not isinstance(v, str) or not ID_RE.fullmatch(v):
            raise bad(f"ref.{f} is required (letters, digits, _ . : @ -; at most 128)", location=f"ref.{f}")
        out[f] = v
    return out


def ref_key(ref: dict[str, str]) -> str:
    return ":".join([ref["kind"], *(ref[f] for f in REF_FIELDS[ref["kind"]])])


# ====================================================================== cases
def _text(v: Any, where: str, limit: int, empty: bool = True) -> str:
    if v is None:
        v = ""
    if not isinstance(v, str):
        raise bad(f"{where} must be text", location=where)
    v = v.strip()
    if not v and not empty:
        raise bad(f"{where} is required", location=where)
    if len(v) > limit:
        raise bad(f"{where} is longer than {limit} characters", location=where)
    return v


def case_input(kind: str, raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise bad("input must be an object", location="input")
    if len(json.dumps(raw)) > INPUT_LIMIT:
        raise bad(f"input is larger than {INPUT_LIMIT} bytes", location="input")
    if kind == "studio-workflow":
        if not isinstance(raw.get("inputs", {}), dict):
            raise bad("input.inputs must be an object of run inputs", location="input.inputs")
        return {"inputs": raw.get("inputs") or {}, **{k: v for k, v in raw.items() if k != "inputs"}}
    if kind == "workflow":
        mode = raw.get("mode", "fixture")
        if mode == "live":
            raise ApiError(400, "effects_not_isolated", "live runs of a workflow have external effects (pull requests, "
                           "pushes) that cannot be isolated: use a fixture or native case", location="input.mode")
        if mode not in ("fixture", "native"):
            raise bad("input.mode must be fixture or native", location="input.mode")
        if raw.get("fixture") is not None and not isinstance(raw.get("fixture"), str):
            raise bad("input.fixture must be a fixture name", location="input.fixture")
        if not isinstance(raw.get("inputs", {}) or {}, dict):
            raise bad("input.inputs must be an object", location="input.inputs")
        return {**raw, "mode": mode}
    objective = _text(raw.get("objective"), "input.objective", OBJECTIVE_LIMIT, empty=False)
    if raw.get("tasks") is not None and not isinstance(raw.get("tasks"), list):
        raise bad("input.tasks must be a list", location="input.tasks")
    return {**raw, "objective": objective}


def criterion(raw: Any, at: str, n: int) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise bad(f"{at} must be an object", location=at)
    kind = raw.get("kind")
    cid = raw.get("id") or f"c{n}"
    if not isinstance(cid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", cid):
        raise bad(f"{at}.id: letters, digits, _ and - (at most 32)", location=f"{at}.id")
    out: dict[str, Any] = {"id": cid, "kind": kind}
    if kind in ("status", "exit"):
        exp = raw.get("expected")
        if not isinstance(exp, str) or not exp.strip() or len(exp) > 100:
            raise bad(f"{at}.expected is required", location=f"{at}.expected")
        if kind == "status" and exp not in STATUSES:
            raise bad(f"{at}.expected: one of {', '.join(STATUSES)}", location=f"{at}.expected")
        out["expected"] = exp.strip()
    elif kind == "output":
        path = raw.get("path")
        if not isinstance(path, str) or not path.strip() or len(path) > 300:
            raise bad(f"{at}.path is required (dotted, e.g. result.summary)", location=f"{at}.path")
        op = raw.get("op", "equals")
        if op not in OPS:
            raise bad(f"{at}.op: one of {', '.join(OPS)}", location=f"{at}.op")
        out |= {"path": path.strip(), "op": op}
        if op != "exists":
            if "expected" not in raw:
                raise bad(f"{at}.expected is required for {op}", location=f"{at}.expected")
            exp = raw["expected"]
            if op in ("gte", "lte") and not _finite(exp):
                raise bad(f"{at}.expected must be a number for {op}", location=f"{at}.expected")
            if op == "matches":
                try:
                    re.compile(str(exp))
                except re.error as exc:
                    raise bad(f"{at}.expected is not a valid pattern: {exc}", location=f"{at}.expected") from None
            out["expected"] = exp
    elif kind == "no-errors":
        pass
    elif kind == "judge":
        out["text"] = _text(raw.get("text"), f"{at}.text", 2000, empty=False)
    elif kind == "max-usage":
        if raw.get("metric") not in METRICS:
            raise bad(f"{at}.metric: one of {', '.join(METRICS)}", location=f"{at}.metric")
        lim = raw.get("limit")
        if not _finite(lim) or lim < 0:
            raise bad(f"{at}.limit must be a non-negative number", location=f"{at}.limit")
        out |= {"metric": raw["metric"], "limit": lim}
    else:
        raise bad(f"{at}.kind: one of status, exit, output, no-errors, judge, max-usage", location=f"{at}.kind")
    return out


def criteria(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or not raw:
        raise bad("criteria: at least one criterion", location="criteria")
    if len(raw) > CRITERIA_LIMIT:
        raise bad(f"criteria: at most {CRITERIA_LIMIT}", location="criteria")
    out = [criterion(c, f"criteria[{i}]", i + 1) for i, c in enumerate(raw)]
    ids = [c["id"] for c in out]
    if len(set(ids)) != len(ids):
        raise bad("criteria: ids must be unique", location="criteria")
    return out


def case_draft(kind: str, raw: Any, base: dict[str, Any] | None = None) -> dict[str, Any]:
    """A validated CaseDraft; with `base`, `raw` is a partial update of it."""
    if not isinstance(raw, dict):
        raise bad("a case is an object")
    cur = dict(base or {})
    get = lambda k, d=None: raw[k] if k in raw else cur.get(k, d)  # noqa: E731
    out = {"title": _text(get("title"), "title", TITLE_LIMIT, empty=False),
           "input": case_input(kind, get("input", {})),
           "criteria": criteria(get("criteria")),
           "holdout": get("holdout", False), "enabled": get("enabled", True),
           "notes": _text(get("notes", ""), "notes", TEXT_LIMIT)}
    for k in ("holdout", "enabled"):
        if not isinstance(out[k], bool):
            raise bad(f"{k} must be true or false", location=k)
    return out


# ====================================================================== scoring
_MISSING = object()
_INDEX = re.compile(r"-?[0-9]+")
_POSITION = re.compile(r"[0-9]+")


def lookup(value: Any, path: str) -> Any:
    cur = value
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and _INDEX.fullmatch(part) and -len(cur) <= int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return _MISSING
    return cur


def _finite(v: Any) -> bool:
    """A JSON number that is not a boolean, NaN or an infinity (an int of any size is finite)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    return isinstance(v, int) or math.isfinite(v)


def _num(v: Any) -> int | float | None:
    """A JSON number as it is (an int stays an int: Python compares ints and floats exactly, without float rounding
    or overflow), never a boolean, a string that looks like one, or NaN."""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
        return None
    return v


def same(a: Any, b: Any) -> bool:
    """JSON equality: true is not 1, "001" is not "1" nor 1; 1 and 1.0 are the same number."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b  # exact: 2**63 + 1 is not 2**63, 1 is 1.0
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return type(a) is type(b) and a == b


def _short(v: Any, n: int = 120) -> str:
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
    return s if len(s) <= n else s[:n] + "…"


def score_criterion(c: dict[str, Any], res: dict[str, Any]) -> dict[str, Any]:
    """One deterministic criterion against an execute() result (`judge` stays unknown: the agent scores it)."""
    ex = res.get("execution") or {}
    out = {"id": c["id"], "basis": "deterministic"}
    k = c["kind"]
    if k == "status":
        got = ex.get("status")
        ok = got == c["expected"]
        return out | {"verdict": "pass" if ok else "fail", "detail": f"expected {c['expected']}, got {got}"}
    if k == "exit":
        got = res.get("exit")
        ok = same(got, c["expected"])
        return out | {"verdict": "pass" if ok else "fail", "detail": f"expected {c['expected']}, got {got}"}
    if k == "no-errors":
        errs = list(res.get("errors") or [])
        if ex.get("error"):
            errs.insert(0, ex["error"])
        if ex.get("status") == "failed" and not errs:
            errs = ["the run failed"]
        return out | {"verdict": "fail" if errs else "pass",
                      "detail": "; ".join(_short(e) for e in errs[:3]) if errs else "no errors"}
    if k == "max-usage":
        got = (res.get("usage") or {}).get(c["metric"])
        n = _num(got)
        if n is None or _num(c["limit"]) is None:
            return out | {"verdict": "unknown", "detail": f"{c['metric']} was not reported"}
        return out | {"verdict": "pass" if n <= c["limit"] else "fail",
                      "detail": f"{c['metric']} {got} (limit {c['limit']})"}
    if k == "output":
        got = lookup(res.get("output"), c["path"])
        op = c["op"]
        if got is _MISSING:
            return out | {"verdict": "fail", "detail": f"{c['path']} is not in the output"}
        if op == "exists":
            return out | {"verdict": "pass", "detail": f"{c['path']} = {_short(got)}"}
        exp = c["expected"]
        if op == "equals":
            ok = same(got, exp)
        elif op == "contains":
            if isinstance(got, list):
                ok = any(same(x, exp) for x in got)
            elif isinstance(got, dict):
                ok = isinstance(exp, str) and exp in got
            else:
                ok = str(exp).lower() in str(got).lower()
        elif op == "matches":
            ok = re.search(str(exp), got if isinstance(got, str) else json.dumps(got, default=str)) is not None
        else:
            a, b = _num(got), _num(exp)
            if a is None or b is None:
                return out | {"verdict": "fail", "detail": f"{c['path']} = {_short(got)} is not a number"}
            ok = a >= b if op == "gte" else a <= b
        return out | {"verdict": "pass" if ok else "fail", "detail": f"{c['path']} = {_short(got)} ({op} {_short(exp)})"}
    return out | {"basis": "agent", "verdict": "unknown", "detail": "not judged"}


def combine(executed: bool, verdicts: list[dict[str, Any]]) -> str:
    if not executed:
        return "error"
    vs = [v["verdict"] for v in verdicts]
    if "fail" in vs:
        return "fail"
    if "unknown" in vs or not vs:
        return "unknown"
    return "pass"


COMPARABLE = ("pass", "fail")


def empty_tally() -> dict[str, int]:
    return {"pass": 0, "fail": 0, "error": 0, "unknown": 0, "total": 0}


def score(results: list[dict[str, Any]]) -> dict[str, Any]:
    t, h = empty_tally(), empty_tally()
    for r in results:
        side = h if r.get("holdout") else t
        side[r["verdict"]] += 1
        side["total"] += 1
    return {"training": t, "holdout": h, "results": results}


def compare(base: dict[str, str], cand: dict[str, str]) -> tuple[list[str], list[str]]:
    """(regressions, fixed) from case id → verdict maps. A regression passed on the baseline and does not now; a fix
    failed on the baseline and passes now (an error or unknown baseline proves nothing, so it fixes nothing)."""
    reg = sorted(c for c, v in cand.items() if base.get(c) == "pass" and v != "pass")
    fixed = sorted(c for c, v in cand.items() if base.get(c) == "fail" and v == "pass")
    return reg, fixed


def incomparable(base: dict[str, str], cand: dict[str, str], ids: list[str]) -> list[str]:
    """Cases whose baseline or candidate verdict is missing, an error or unknown: they cannot back a recommendation."""
    return sorted(i for i in ids if base.get(i) not in COMPARABLE or cand.get(i) not in COMPARABLE)


def verdict_state(reg: list[str], fixed: list[str], unsure: list[str]) -> str:
    """The candidate state after a complete check: recommended only with fixes, no regression and nothing unsure."""
    if reg:
        return "regressed"
    return "recommended" if fixed and not unsure else "evaluated"


# ====================================================================== diff
def diff(a: Any, b: Any, path: str = "", out: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    out = [] if out is None else out
    if len(out) >= DIFF_LIMIT:
        return out
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b), key=str):
            p = f"{path}.{k}" if path else str(k)
            if k not in a:
                out.append({"path": p, "op": "add", "after": b[k]})
            elif k not in b:
                out.append({"path": p, "op": "remove", "before": a[k]})
            else:
                diff(a[k], b[k], p, out)
            if len(out) >= DIFF_LIMIT:
                break
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for i, (x, y) in enumerate(zip(a, b)):
            diff(x, y, f"{path}.{i}" if path else str(i), out)
    elif a != b:
        out.append({"path": path or "(root)", "op": "change", "before": a, "after": b})
    return out[:DIFF_LIMIT]


def apply_changes(definition: Any, changes: Any) -> Any:
    """A copy of `definition` with `[{op: set|remove, path, value}]` applied (dotted paths; list items by index)."""
    import copy

    if not isinstance(changes, list) or not changes:
        raise ValueError("changes must be a non-empty list")
    doc = copy.deepcopy(definition)
    for i, ch in enumerate(changes[:200]):
        if not isinstance(ch, dict) or not isinstance(ch.get("path"), str) or not ch["path"]:
            raise ValueError(f"changes[{i}]: an object with a path")
        parts = ch["path"].split(".")
        cur = doc
        for p in parts[:-1]:
            if isinstance(cur, dict):
                cur = cur.setdefault(p, {})
            elif isinstance(cur, list) and _POSITION.fullmatch(p) and int(p) < len(cur):
                cur = cur[int(p)]
            else:
                raise ValueError(f"changes[{i}]: {ch['path']} does not exist")
        last, op = parts[-1], ch.get("op", "set")
        if isinstance(cur, list):
            if not _POSITION.fullmatch(last) or int(last) > len(cur):
                raise ValueError(f"changes[{i}]: {ch['path']} is not a list position")
            idx = int(last)
            if op == "remove":
                if idx >= len(cur):
                    raise ValueError(f"changes[{i}]: {ch['path']} does not exist")
                cur.pop(idx)
            elif idx == len(cur):
                cur.append(ch.get("value"))
            else:
                cur[idx] = ch.get("value")
        elif isinstance(cur, dict):
            if op == "remove":
                cur.pop(last, None)
            elif op == "set":
                cur[last] = ch.get("value")
            else:
                raise ValueError(f"changes[{i}].op: set or remove")
        else:
            raise ValueError(f"changes[{i}]: {ch['path']} is inside a value")
    return doc
