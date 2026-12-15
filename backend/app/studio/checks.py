"""Agent Studio checks: the typed assertions of a debug plan, their evaluation over committed facts and the run's
check verdict.

An assertion rule (`kind: assert`) is one of three checks:

- `threshold` (the default): a Boolean `expr` over the step's operands, or `{target, operator, expected, unit?}`;
- `evidence`: every operand named in `evidence` is committed and readable;
- `recurrence`: warns when a rejected hypothesis comes back against the same context: `hypothesis` (an operand),
  `context` (operands) and `rejected` (a Boolean `expr` saying the step rejected it). Only the first recurrence of
  one (hypothesis, context) warns.

`severity` is `required` (default) or `warning`; `required` (default: a required severity) says whether the check
has to apply: a required check that is skipped needs a documented `applicability` to pass. `pause: true` makes a
required assertion observational in the debugger: a verdict other than pass holds the run before the next step.
Neither changes a route. A rule may declare the `unit` of its operands; an operand whose type carries another unit
is rejected before the run starts (`unit_problems`).

A verdict row stores pass, fail or unknown in `check_result.verdict` and the rest of the Assertion record in its
`operands` JSON (`record`): `status` (evaluated or skipped), `severity`, `required`, `evidence` per operand (present,
missing or restricted: restricted when the rule's author may not read it at evaluation), the operand values the
author may read, their exact `refs` (data version, data id, type) and the rule's own fields (`spec`). Missing or restricted
evidence makes the verdict unknown, never pass, and a restricted value is never stored. `view` is the read
projection: `skipped` is a verdict of its own, and an operand the reader may not see is withheld with the outcome it
decided.

The run's check verdict (`summary`) folds its recorded verdicts: a failed required assertion fails it, a required
unknown (or a required skip without an applicability rule) keeps it from passing, and warnings are listed apart: a
warning alone never fails or blocks it.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .impls import expr

SEVERITIES = ("required", "warning")
CHECKS = ("threshold", "evidence", "recurrence")
OPERATORS = {"<": "<", "<=": "<=", ">": ">", ">=": ">=", "==": "==", "!=": "!="}
STATUSES = ("evaluated", "skipped")
EVIDENCE = ("present", "missing", "restricted")


def severity(rule: dict[str, Any]) -> str:
    return rule.get("severity") or "required"


def required(rule: dict[str, Any]) -> bool:
    r = rule.get("required")
    return severity(rule) == "required" if r is None else bool(r)


def check_of(rule: dict[str, Any]) -> str:
    return rule.get("check") or "threshold"


def _expr_names(src: Any) -> list[str]:
    try:
        return sorted(expr.names_of(expr.Parser(str(src)).parse()))
    except expr.ExprError:
        return []


def names(rule: dict[str, Any]) -> list[str]:
    """The operands a rule reads (its evidence), in a stable order."""
    k = check_of(rule)
    if k == "evidence":
        return list(dict.fromkeys(rule.get("evidence") or []))
    if k == "recurrence":
        return list(dict.fromkeys([rule.get("hypothesis"), *(rule.get("context") or []),
                                   *_expr_names(rule.get("rejected") or "")]))
    if rule.get("target") is not None:
        return [rule["target"]]
    return _expr_names(rule.get("expr") or "")


def _number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def problems(rule: dict[str, Any], at: str) -> list[tuple[str, str]]:
    """(message, location) of what is wrong with the assertion fields of a rule."""
    out = []
    if rule.get("severity") is not None and rule["severity"] not in SEVERITIES:
        out.append(("severity is required or warning", f"{at}.severity"))
    if rule.get("pause") is not None and not isinstance(rule["pause"], bool):
        out.append(("pause is a Boolean", f"{at}.pause"))
    if rule.get("required") is not None and not isinstance(rule["required"], bool):
        out.append(("required is a Boolean", f"{at}.required"))
    if rule.get("applicability") is not None and not (isinstance(rule["applicability"], str)
                                                      and rule["applicability"].strip()):
        out.append(("applicability documents when the check applies", f"{at}.applicability"))
    if rule.get("unit") is not None and not (isinstance(rule["unit"], str) and rule["unit"]):
        out.append(("unit is a unit name", f"{at}.unit"))
    if rule.get("kind") != "assert":
        return out
    k = check_of(rule)
    if k not in CHECKS:
        out.append(("check is threshold, evidence or recurrence", f"{at}.check"))
    elif k == "threshold" and rule.get("target") is not None:
        if not isinstance(rule["target"], str) or not rule["target"]:
            out.append(("target names an operand", f"{at}.target"))
        if rule.get("operator") not in OPERATORS:
            out.append(("operator is one of " + ", ".join(OPERATORS), f"{at}.operator"))
        if not _number(rule.get("expected")):
            out.append(("expected is a number", f"{at}.expected"))
        if rule.get("expr") is not None:
            out.append(("give either expr or target", f"{at}.expr"))
    elif k == "threshold" and not isinstance(rule.get("expr"), str):
        out.append(("a threshold check has an expr or a target", f"{at}.expr"))
    elif k == "evidence":
        ev = rule.get("evidence")
        if not isinstance(ev, list) or not ev or not all(isinstance(x, str) and x for x in ev):
            out.append(("evidence lists the operands that must be present", f"{at}.evidence"))
    elif k == "recurrence":
        if not isinstance(rule.get("hypothesis"), str) or not rule["hypothesis"]:
            out.append(("hypothesis names an operand", f"{at}.hypothesis"))
        ctx = rule.get("context")
        if not isinstance(ctx, list) or not all(isinstance(x, str) and x for x in ctx):
            out.append(("context lists operands", f"{at}.context"))
        if not isinstance(rule.get("rejected"), str):
            out.append(("rejected is a Boolean expression", f"{at}.rejected"))
        else:
            try:
                expr.Parser(rule["rejected"]).parse()
            except expr.ExprError as exc:
                out.append((str(exc), f"{at}.rejected"))
    return out


def pauses(rule: dict[str, Any], verdict: str) -> bool:
    """Whether the verdict of `rule` holds the run: a required observational assertion that did not pass."""
    return rule.get("kind") == "assert" and bool(rule.get("pause")) and severity(rule) == "required" \
        and verdict != "pass"


# ====================================================================== units, before a run starts
NUMERIC = ("integer", "positiveInteger", "nonNegativeInteger", "finiteNumber", "number")


def _type_info(types: dict[str, Any], t: Any) -> tuple[str | None, str | None]:
    """(scalar base, unit) of a data record's type, a unit set on an alias winning over the aliased one."""
    unit, seen = None, 0
    while seen < 16:
        if isinstance(t, str):
            t = {"ref": t}
        if isinstance(t, dict) and "type" in t and "kind" not in t and "ref" not in t:
            t = t["type"]
        if not isinstance(t, dict):
            return None, unit
        unit = unit or t.get("unit")
        if "ref" not in t:
            return t.get("base"), unit
        t, seen = types.get(t["ref"]), seen + 1
    return None, unit


def _site_node(d: dict[str, Any], site: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """(node, data records in its scope) of a site (`Loop/Node` or `Node`) of one workflow definition."""
    nodes, data = d.get("nodes") or {}, dict(d.get("data") or {})
    parts = site.split("/")
    for p in parts[:-1]:
        n = nodes.get(p)
        if not isinstance(n, dict) or n.get("kind") != "loop":
            return None
        data.update(n.get("data") or {})
        nodes = n.get("nodes") or {}
    n = nodes.get(parts[-1])
    return (n, data) if isinstance(n, dict) else None


def operand_types(rule: dict[str, Any], d: dict[str, Any], types: dict[str, Any]
                  ) -> dict[str, tuple[str | None, str | None]] | None:
    """Each operand of `rule` bound at the rule's site in workflow `d` → (scalar base, unit) of its type; None when
    the site is not in `d`."""
    hit = _site_node(d, str(rule.get("site") or ""))
    if hit is None:
        return None
    n, data = hit
    ports = {**(n.get("in") or {}), **(n.get("out") or {})}
    out = {}
    for name in names(rule):
        rec = data.get(ports.get(name)) if isinstance(ports.get(name), str) else None
        if isinstance(rec, dict):
            out[name] = _type_info(types, rec.get("type"))
    return out


def unit_problems(rules: list[dict[str, Any]], defs: list[dict[str, Any]], types: dict[str, Any]
                  ) -> list[dict[str, Any]]:
    """The assertions whose units do not fit the operands they compare in the workflows of one release: a declared
    `unit` other than the unit of the compared operand's type (the `target`, else every numeric operand; a unitless
    type has none), or one expression comparing numeric operands of two units. Checked when a debug run is launched,
    so before anything runs and any check activates."""
    out = []
    for i, r in enumerate(rules):
        if r.get("kind") != "assert" or check_of(r) != "threshold":
            continue
        for d in defs:
            ops = operand_types(r, d, types)
            if not ops:
                continue
            nums = {n: u for n, (base, u) in ops.items() if base in NUMERIC
                    and (r.get("target") is None or n == r["target"])}
            want = r.get("unit")
            wrong = sorted(n for n, u in nums.items() if want is not None and u != want)
            if wrong:
                n = wrong[0]
                out.append({"code": "incompatible_unit", "path": f"rules[{i}].unit", "rule": r["id"],
                            "message": f"{r['id']} compares {n} ({nums[n] or 'no unit'}) in {want}"})
                break
            if len(set(nums.values())) > 1:
                (a, ua), (b, ub) = sorted(nums.items(), key=lambda x: (x[1] or "", x[0]))[:2]
                out.append({"code": "incompatible_unit", "path": f"rules[{i}]", "rule": r["id"],
                            "message": f"{r['id']} compares {a} ({ua or 'no unit'}) with {b} ({ub or 'no unit'})"})
                break
    return out


# ====================================================================== evaluation, inside the committing transaction
def _fields(rule: dict[str, Any]) -> dict[str, Any]:
    keep = ("site", "call", "round", "phase", "check", "expr", "target", "operator", "expected", "unit",
            "evidence", "hypothesis", "context", "rejected", "applicability")
    return {k: rule[k] for k in keep if rule.get(k) is not None}


def _key(rule: dict[str, Any], values: dict[str, Any]) -> str:
    raw = json.dumps([values.get(rule["hypothesis"]), [values.get(c) for c in rule.get("context") or []]],
                     sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def evaluate(rule: dict[str, Any], phase: str, operands: dict[str, Any], refs: dict[str, dict[str, Any]],
             restricted: set[str], prior: list[dict[str, Any]], version: str | None = None) -> tuple[str, dict[str, Any]]:
    """(stored verdict, record) of one assertion over the operands a step bound (before) or committed (after). Every
    readable operand is kept with its ref; a restricted one is dropped. `restricted`: the operands the rule's author may not read now; `prior`: the records this rule left earlier in
    the run tree (for a recurrence)."""
    want = names(rule)
    evidence = {n: "restricted" if n in restricted else "present" if n in operands else "missing" for n in want}
    values = {n: v for n, v in operands.items() if n not in restricted}
    rec: dict[str, Any] = {"status": "evaluated", "severity": severity(rule), "required": required(rule),
                           "phase": phase, "check": check_of(rule), "evidence": evidence, "operands": values,
                           "refs": {n: r for n, r in refs.items() if n not in restricted},
                           "spec": _fields(rule)}
    if version:
        rec["ruleVersion"] = version
    if any(e != "present" for e in evidence.values()):
        return "unknown", rec
    k = check_of(rule)
    if k == "evidence":
        return ("pass" if all(values[n] is not None for n in want) else "unknown"), rec
    if k == "recurrence":
        try:
            rejected = expr.run(str(rule["rejected"]), values) is True
        except expr.ExprError:
            return "unknown", rec
        key = _key(rule, values)
        before = [p for p in prior if (p.get("recurrence") or {}).get("key") == key]
        first = next((p for p in before if p["recurrence"].get("rejected")), None)
        warned = any(p["recurrence"].get("warned") for p in before)
        rec["recurrence"] = {"key": key, "rejected": rejected, "warned": bool(first) and not warned,
                             "of": (first or {}).get("refs")}
        return ("fail" if first and not warned else "pass"), rec
    try:
        if rule.get("target") is not None:
            src = f"{rule['target']} {OPERATORS[rule['operator']]} {json.dumps(rule['expected'])}"
            ok = expr.run(src, values)
        else:
            ok = expr.run(str(rule["expr"]), values)
    except expr.ExprError:
        return "unknown", rec
    return ("pass" if ok is True else "fail"), rec


def skipped(rule: dict[str, Any], version: str | None = None) -> tuple[str, dict[str, Any]]:
    """The record of an assertion whose site never ran: `skipped` (stored as unknown), with its applicability."""
    rec = {"status": "skipped", "severity": severity(rule), "required": required(rule),
           "phase": rule.get("phase") or "after", "check": check_of(rule),
           "evidence": {n: "missing" for n in names(rule)}, "operands": {}, "refs": {}, "spec": _fields(rule)}
    if version:
        rec["ruleVersion"] = version
    return "unknown", rec


def record_of(stored: Any) -> dict[str, Any]:
    """A stored `operands` JSON as a record (a row written before the record existed holds the bare values)."""
    if isinstance(stored, dict) and "status" in stored and "operands" in stored:
        return stored
    return {"status": "evaluated", "operands": stored if isinstance(stored, dict) else {}, "refs": {}, "evidence": {}}


def view(verdict: str, stored: Any, hidden: set[str] | None = None) -> dict[str, Any]:
    """The read projection of one verdict: `skipped` apart from unknown (a failed `warning` is a warning: it stays a
    fail of severity warning), and an operand the reader may not see now (`hidden`) withheld — with the outcome it decided, which would disclose it."""
    rec = dict(record_of(stored))
    out = {"verdict": "skipped" if rec.get("status") == "skipped" else verdict,
           **{k: rec[k] for k in ("status", "severity", "required", "evidence", "phase", "check", "spec",
                                  "ruleVersion", "recurrence") if k in rec},
           "operands": dict(rec.get("operands") or {}), "refs": dict(rec.get("refs") or {})}
    gone = sorted((hidden or set()) & set(out["operands"]))
    if gone:
        for n in gone:
            out["operands"].pop(n, None)
            out["refs"].pop(n, None)
            out["evidence"] = dict(out.get("evidence") or {}, **{n: "restricted"})
        out["verdict"] = "unknown"
        out.pop("recurrence", None)
    return out


def summary(rules: list[dict[str, Any]], verdicts: list[dict[str, Any]]) -> dict[str, Any]:
    """The run's check verdict over its recorded verdicts: fail / unknown / pass from the required assertions (none
    recorded: pass), the first failure, the unknowns (also a required skip without an applicability rule), the skips
    and the warnings apart."""
    by_id = {r["id"]: r for r in rules}

    def sev(v: dict[str, Any]) -> str:
        return v.get("severity") or severity(by_id.get(v["rule"], {}))

    required_ = [v for v in verdicts if sev(v) == "required"]
    warnings = [v for v in verdicts if sev(v) == "warning"]
    skips = [v for v in verdicts if v["verdict"] == "skipped"]
    blocked = [v for v in skips if sev(v) == "required" and v.get("required", True)
               and not ((v.get("spec") or {}).get("applicability") or (by_id.get(v["rule"]) or {}).get("applicability"))]
    kinds = {v["verdict"] for v in required_}
    unknown = [v for v in required_ if v["verdict"] == "unknown"] + blocked
    verdict = "fail" if "fail" in kinds else "unknown" if unknown else "pass"
    first = next((v for v in required_ if v["verdict"] == "fail"), None)
    return {"verdict": verdict, "required": {k: sum(v["verdict"] == k for v in required_)
                                             for k in ("pass", "fail", "unknown")},
            "firstFailure": first, "unknown": unknown, "skipped": skips,
            "warnings": [v for v in warnings if v["verdict"] not in ("pass", "skipped")]}
