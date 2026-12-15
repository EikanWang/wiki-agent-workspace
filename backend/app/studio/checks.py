"""Agent Studio check verdicts: the severity of a debug plan's assertion and the run's check verdict.

An assertion rule is `required` (default) or a `warning`; `pause: true` makes a required assertion observational
in the debugger: a verdict other than pass holds the run before the next step (after the checked step committed, so
its output stays visible), and the run continues on an explicit command. Neither severity changes a route.

The run's check verdict (`summary`) folds its recorded verdicts: a failed required assertion fails it, a required
unknown (missing evidence) keeps it from passing, and warnings are listed apart: a warning alone never fails or
blocks it.
"""

from __future__ import annotations

from typing import Any

SEVERITIES = ("required", "warning")


def severity(rule: dict[str, Any]) -> str:
    return rule.get("severity") or "required"


def problems(rule: dict[str, Any], at: str) -> list[tuple[str, str]]:
    """(message, location) of what is wrong with the severity / pause of a rule."""
    out = []
    if rule.get("severity") is not None and rule["severity"] not in SEVERITIES:
        out.append(("severity is required or warning", f"{at}.severity"))
    if rule.get("pause") is not None and not isinstance(rule["pause"], bool):
        out.append(("pause is a Boolean", f"{at}.pause"))
    return out


def pauses(rule: dict[str, Any], verdict: str) -> bool:
    """Whether the verdict of `rule` holds the run: a required observational assertion that did not pass."""
    return rule.get("kind") == "assert" and bool(rule.get("pause")) and severity(rule) == "required" \
        and verdict != "pass"


def summary(rules: list[dict[str, Any]], verdicts: list[dict[str, Any]]) -> dict[str, Any]:
    """The run's check verdict over its recorded verdicts: fail / unknown / pass from the required assertions (none
    recorded: pass), the first failure, and the warnings apart."""
    sev = {r["id"]: severity(r) for r in rules}
    required = [v for v in verdicts if sev.get(v["rule"], "required") == "required"]
    warnings = [v for v in verdicts if sev.get(v["rule"]) == "warning"]
    kinds = {v["verdict"] for v in required}
    verdict = "fail" if "fail" in kinds else "unknown" if "unknown" in kinds else "pass"
    first = next((v for v in required if v["verdict"] == "fail"), None)
    return {"verdict": verdict, "required": {k: sum(v["verdict"] == k for v in required) for k in ("pass", "fail",
                                                                                                    "unknown")},
            "firstFailure": first, "unknown": [v for v in required if v["verdict"] == "unknown"],
            "warnings": [v for v in warnings if v["verdict"] != "pass"]}
