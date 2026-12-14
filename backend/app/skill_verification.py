"""Candidate verification of a Skill package draft (requirements V7, modules/03-Skills.md §2 row C, §8.1 "Candidate
execution": E06, E14, E22).

This host offers no candidate-release host tests: no authorized isolated runner runs a draft's package through an
approved candidate release before it is published. What it does support, in order, is check → publish → approve for
a release → adopt at a caller (the publication flow of library.py). This module tells the author that order and the
prerequisite that is missing, and refuses a verification request; neither writes anything.

Opening a package (a draft, or Open bound Skill) is not verifying an invocation: it re-reads the package bytes and
compares them with the identity the binding pins. Only a run records which package an invocation actually loaded."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from .deps import AppContext, require_auth, require_auth_mutating
from .errors import ApiError
from .skill_packages import PackageProblem, _api, _scope, store

router = APIRouter(dependencies=[Depends(_scope)])

MISSING = ["an approved candidate release that binds the draft's snapshot to its role",
           "an authorized isolated runner that executes that release through the host"]
REASON = ("this host offers no candidate-release host tests: " + " and ".join(MISSING) + " are not available, so a "
          "draft cannot be run before it is published (its check verifies the package, not an invocation)")
OPENING = ("Opening a package verifies its bytes against the identity its binding pins; it does not run it, and it "
           "does not show which package an invocation loaded (a run's invocation record does)")


def _order(checked: bool) -> list[dict[str, Any]]:
    return [
        {"step": "check", "offered": True, "done": checked,
         "what": "the package check of the saved snapshot (POST …/check)"},
        {"step": "host test", "offered": False, "done": False, "reason": REASON},
        {"step": "publish", "offered": True, "done": False, "requires": "the checked snapshot",
         "what": "the next revision of the Skill the draft was forked from (POST /library/skills/publish)"},
        {"step": "approve", "offered": True, "done": False,
         "what": "a new release of the family binding the revision to one role (POST /library/skills/approve)"},
        {"step": "adopt", "offered": True, "done": False,
         "what": "a new caller revision bound to that release, previewed then committed (…/adoptions)"},
    ]


def verification(ctx: AppContext, draft_id: str) -> dict[str, Any]:
    d = store(ctx).get(draft_id)
    check = d.get("check")
    checked = bool(check and check.get("ok"))  # the check of the head snapshot (a check belongs to one snapshot)
    return {"draft": draft_id, "snapshot": d.get("snapshot"), "available": False, "missing": list(MISSING),
            "reason": REASON, "order": _order(checked), "opening": OPENING}


@router.get("/skill-packages/drafts/{draft_id}/verification")
def get_verification(draft_id: str, ctx: AppContext = Depends(require_auth)):
    """The host-supported order of test and publication for this draft, and why the host test step is absent."""
    try:
        return verification(ctx, draft_id)
    except PackageProblem as exc:
        raise _api(exc) from None


@router.post("/skill-packages/drafts/{draft_id}/verification")
def run_verification(draft_id: str, ctx: AppContext = Depends(require_auth_mutating)):
    """Verify the draft through a candidate release: refused on this host (409 `VERIFICATION_UNAVAILABLE`, naming the
    missing prerequisites). Nothing is written: no release, revision, run, check or file."""
    try:
        v = verification(ctx, draft_id)
    except PackageProblem as exc:
        raise _api(exc) from None
    raise ApiError(409, "VERIFICATION_UNAVAILABLE", REASON, {"missing": v["missing"], "order": v["order"]})
