"""Scripted agent output for the acceptance repository (tests/acceptance/evidence_repo.py): what a careful
Implementation Agent hands off at commit X, and what a careful Review Agent reports at X and Y. The fake agents emit
them, so the app's validation, storage, rounds and evidence panel are checked end to end without a model."""

from __future__ import annotations

from typing import Any


def src(info: dict[str, Any], label: str, path: str, key: str, supports: str, commit: str | None = None) -> dict[str, Any]:
    a, b = info["lines"][key]
    return {"kind": "source", "label": label, "commit": commit or info["x"], "path": path, "startLine": a, "endLine": b, "supports": supports}


def spec(info: dict[str, Any], key: str = "spec_prohibit", commit: str | None = None) -> dict[str, Any]:
    a, b = info["lines"][key]
    return {"kind": "spec", "label": "Clause 3.3" if key == "spec_prohibit" else "Clause 3.2", "name": "FlagLink", "version": "1.2",
            "clause": "3.3 Prohibited combinations" if key == "spec_prohibit" else "3.2 Allowed combinations",
            "path": "spec/FLAGS.md", "commit": commit or info["x"], "startLine": a, "endLine": b, "prohibits": key == "spec_prohibit",
            "supports": "A+B without C is prohibited." if key == "spec_prohibit" else "A+B+C is allowed."}


def handoff_x(info: dict[str, Any], pr: str) -> dict[str, Any]:
    """At X: the wrapper path is proven to add C; the bypass path is not verified."""
    return {
        "schemaVersion": 1, "pr": pr, "targetCommit": info["x"],
        "summary": "Adds submit_fast and submit_plugin next to submit_safe.",
        "behaviorChanges": [{"id": "b1", "text": "submit_fast submits with A+B computed by _tune.", "status": "inferred",
                             "evidence": [src(info, "Fast call", "lib/launch.py", "fast_call", "submit_fast passes the tuned bits on.")]}],
        "keyDependencies": [{"name": "flaglink.submit", "kind": "external", "version": "1.2", "reliesOn": "the flags combination is allowed",
                             "contract": "spec/FLAGS.md §3.2–3.3", "status": "observed", "evidence": [spec(info)]}],
        "claims": [
            {"id": "c1", "text": "submit_safe reaches flaglink.submit with A+B+C because _harden adds C.", "status": "observed", "claim": "static",
             "evidence": [src(info, "Call site", "lib/launch.py", "safe_call", "submit_safe calls _harden."),
                          src(info, "Wrapper adds C", "lib/helpers.py", "harden", "_harden ORs in C.")]},
            {"id": "c2", "text": "submit_fast keeps the combination allowed.", "status": "unverified",
             "evidence": []},
        ],
        "coverage": {"examined": ["submit_safe at X"], "gaps": ["submit_fast and submit_plugin were not traced to the boundary"]},
        "unverifiedScope": ["submit_fast (bypass path) at X"],
    }


def finding_bypass(info: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": "F-bypass-ab",
        "summary": "Calling submit_fast sends A+B without C to flaglink.submit, which FlagLink 1.2 §3.3 prohibits.",
        "status": "observed", "action": "block_merge",
        "conditions": ["submit_fast skips the _harden wrapper that adds C"],
        "fix": {"options": ["Route submit_fast through _harden, as submit_safe does."],
                "constraints": ["C must be set at the flaglink.submit boundary, not earlier: _forward passes the bits unchanged."]},
        "steps": [
            {"id": "s1", "text": "_tune(fast=True) sets A and B.", "status": "observed",
             "evidence": [src(info, "Sets A", "lib/helpers.py", "tune_a", "A is the initial bit."),
                          src(info, "Branch condition", "lib/helpers.py", "tune_b", "fast adds B.")]},
            {"id": "s2", "text": "submit_fast forwards the bits through _forward, which adds nothing.", "status": "observed",
             "evidence": [src(info, "Call site", "lib/launch.py", "fast_call", "submit_fast uses _forward, not _harden."),
                          src(info, "Pass-through", "lib/helpers.py", "forward", "_forward returns the bits unchanged.")]},
            {"id": "s3", "text": "On the normal path the wrapper _harden adds C, so submit_safe is allowed.", "status": "observed",
             "evidence": [{**src(info, "Wrapper adds C", "lib/helpers.py", "harden", "_harden ORs in C."),
                           "reused": {"from": "handoff", "commit": info["x"], "reason": "lib/helpers.py is unchanged by the PR at X."}}]},
            {"id": "s4", "text": "FlagLink 1.2 §3.3 prohibits A+B without C.", "status": "observed", "evidence": [spec(info)]},
        ],
        "contract": {
            "api": "flaglink.submit", "call": "submit(payload, _forward(_tune(fast=True)))", "combination": "A+B",
            "spec": {"name": "FlagLink", "version": "1.2", "clause": "3.3 Prohibited combinations", "prohibits": True, "ref": spec(info)},
            "applies": "The final flags are A+B without C, the combination §3.3 excludes.",
            "entries": [{"field": "flags", "value": "A|B", "specTerm": "A+B", "status": "observed",
                         "evidence": [src(info, "Branch condition", "lib/helpers.py", "tune_b", "B is set for fast."),
                                      src(info, "Call site", "lib/launch.py", "fast_call", "No C on this path.")]}],
            "conclusion": "violation", "observedBehavior": "vendor/flaglink.py 1.2 accepts it (returns ok:3).",
        },
        "dependencies": [{"name": "flaglink.submit", "kind": "external", "version": "1.2", "reliesOn": "only allowed combinations are sent",
                          "contract": "spec/FLAGS.md §3.3", "enforcedBy": "nothing: the signature accepts any int; reject A+B at submit_fast or construct flags through _harden",
                          "finding": "contract_violation", "impact": "undefined behavior in FlagLink", "status": "observed",
                          "evidence": [src(info, "Boundary", "vendor/flaglink.py", "boundary", "submit(flags: int) does not constrain combinations.")]}],
        "coverage": {"examined": ["submit_safe, submit_fast, submit_plugin at X"], "gaps": ["callers outside lib/"]},
    }


def review_x(info: dict[str, Any], pr: str) -> dict[str, Any]:
    return {
        "schemaVersion": 1, "pr": pr, "targetCommit": info["x"], "summary": "The fast path bypasses the wrapper that adds C.",
        "findings": [
            finding_bypass(info),
            {"id": "F-plugin-unknown", "summary": "submit_plugin passes plugin-provided bits to flaglink.submit unchecked, so a plugin can send a prohibited combination.",
             "status": "unverified", "action": "verify_before_merge",
             "verify": {"check": "Which bits do the shipped plugin configs set?", "wouldChange": "Any config with A+B and no C makes this block merge."},
             "steps": [{"id": "s1", "text": "submit_plugin forwards plugin_bits unchanged.", "status": "observed",
                        "evidence": [src(info, "Call site", "lib/launch.py", "plugin_call", "No validation before submit.")]},
                       {"id": "s2", "text": "The plugin bits are unknown at review time.", "status": "unverified", "evidence": []}],
             "contract": {"api": "flaglink.submit", "call": "submit(payload, plugin_bits)",
                          "spec": {"name": "FlagLink", "version": "1.2", "clause": "3.3", "prohibits": True},
                          "entries": [{"field": "flags", "value": None, "specTerm": "?", "status": "unverified", "evidence": []}],
                          "conclusion": "violation"}},
            {"id": "F-device", "summary": "predict() runs on the CPU even on an accelerator host because run() falls back to default_device().",
             "status": "observed", "action": "verify_before_merge", "verify": {"check": "Is CPU intended for predict()?", "wouldChange": "If yes, optional."},
             "steps": [{"id": "A", "text": "predict calls run without a device argument.", "status": "observed",
                        "evidence": [src(info, "Call site", "lib/caller.py", "caller_omits", "No device is passed.")]},
                       {"id": "B", "text": "run takes the fallback branch when device is None.", "status": "observed",
                        "evidence": [src(info, "Branch condition", "lib/device.py", "fallback", "device is None → default_device().")]},
                       {"id": "C", "text": "default_device returns cpu.", "status": "observed",
                        "evidence": [src(info, "Wrong device", "lib/config.py", "wrong_device", "Hard-coded cpu.")]}]},
            {"id": "F-order", "summary": "primary() returns a different name when registry.names() is replaced by a conforming implementation, because it relies on an unpromised order.",
             "status": "inferred", "action": "optional_improvement",
             "steps": [{"id": "s1", "text": "registry.names promises no order.", "status": "observed",
                        "evidence": [src(info, "Contract", "lib/registry.py", "unordered", "The docstring guarantees no order.")]},
                       {"id": "s2", "text": "primary takes the first element.", "status": "observed",
                        "evidence": [src(info, "Relies on order", "lib/pick_first.py", "relies_order", "Index 0 of an unordered collection.")]}],
             "dependencies": [{"name": "lib.registry.names", "kind": "internal", "reliesOn": "the first name is alpha", "contract": "docstring: no order",
                               "assumption": "sorted order of the current implementation", "finding": "contract_gap",
                               "impact": "primary() changes when names() is reimplemented", "status": "inferred", "evidence": []}]},
            {"id": "F-runtime", "summary": "test_rejects_a_b fails at X with ok:3, and the root cause is believed to be the missing C.",
             "status": "observed", "action": "verify_before_merge", "verify": {"check": "Confirm with a trace of the flags at submit.", "wouldChange": ""},
             "steps": [{"id": "s1", "text": "The test fails with ok:3.", "status": "observed", "claim": "runtime_outcome",
                        "evidence": [{"kind": "test", "label": "Test run", "name": "tests/test_launch.py::test_rejects_a_b", "command": "python -m pytest -q tests/test_launch.py",
                                      "ran": True, "result": "AssertionError: ok:3 != ok:7", "environment": "python 3.11", "inputs": "payload b'x'"}]},
                       {"id": "s2", "text": "The missing C is the root cause.", "status": "unverified", "claim": "root_cause", "evidence": []}]},
            {"id": "F-flags-cache", "summary": "kernel() picks the naive kernel unless warm('big') ran first, and pick() takes the slow path only when precise and fused are both set.",
             "status": "observed", "action": "optional_improvement",
             "steps": [{"id": "s1", "text": "pick takes the slow path only when both flags are set.", "status": "observed",
                        "evidence": [src(info, "Two flags", "lib/config.py", "two_flags", "precise and fused jointly decide.")]},
                       {"id": "s2", "text": "warm sets the cache mode that kernel reads.", "status": "observed",
                        "evidence": [src(info, "Cache set", "lib/config.py", "cache_set", "The first call fills _cache."),
                                     src(info, "Cache read", "lib/config.py", "cache_read", "kernel reads _cache.")]}],
             "coverage": {"examined": ["lib/config.py at X"], "gaps": ["other callers of warm"]}},
            {"id": "F-claims-observed-without-evidence", "summary": "A claim without evidence.", "status": "observed", "action": "nonsense",
             "steps": [{"id": "s1", "text": "Something happens.", "status": "observed"}]},
        ],
    }


def review_y(info: dict[str, Any], pr: str) -> dict[str, Any]:
    y = info["y"]
    return {
        "schemaVersion": 1, "pr": pr, "targetCommit": y, "previousRound": "R1", "summary": "The bypass is fixed.",
        "findings": [
            {**finding_bypass(info), "state": "resolved", "status": "observed",
             "resolution": {"argument": "submit_fast now calls _harden, which adds C.", "commit": y, "covers": ["s1", "s2", "s3", "s4"],
                            "test": "",
                            "evidence": [{"kind": "source", "label": "Fixed call", "commit": y, "path": "lib/launch.py",
                                          "startLine": info["lines"]["fast_call_y"][0], "endLine": info["lines"]["fast_call_y"][1],
                                          "supports": "submit_fast uses _harden at Y."}]},
             "changeNote": "Y routes submit_fast through _harden."},
            {"id": "F-device", "summary": "predict() runs on the CPU even on an accelerator host because run() falls back to default_device().",
             "status": "observed", "action": "block_merge",
             "steps": [{"id": "B", "text": "run takes the fallback branch when device is None.", "status": "observed",
                        "evidence": [src(info, "Branch condition", "lib/device.py", "fallback", "unchanged at Y", commit=y)]}]},
            {"id": "F-new-test", "summary": "The new test asserts the accepted value instead of a rejection.", "status": "inferred",
             "action": "optional_improvement", "steps": [{"id": "s1", "text": "The test checks ok:7.", "status": "inferred", "evidence": []}]},
        ],
    }


def comments_x(info: dict[str, Any]) -> list[dict[str, Any]]:
    """The review's line comments at X, each reporting its finding, in every comment style; the other findings get a
    general comment from the app."""
    fast, plugin = info["lines"]["fast_call"][0], info["lines"]["plugin_call"][0]
    return [
        {"path": "lib/launch.py", "side": "RIGHT", "line": fast, "severity": "blocker", "category": "correctness", "finding": "F-bypass-ab",
         "body": "This sends A+B without C to `flaglink.submit` (FlagLink 1.2 §3.3 prohibits it): the fast path skips `_harden`, the only place that adds C.",
         "styles": {
             "conversational": "`submit_fast` ends up sending A and B without C: `_tune(fast=True)` sets A and B, and only `_harden` adds C, "
                               "which this path skips. FlagLink 1.2 §3.3 doesn't allow A+B without C, so this needs to go through `_harden` too.",
             "concise": "Skips `_harden`, so A+B goes out without C (prohibited by FlagLink §3.3).",
             "friendly": "Could we route this through `_harden` as well? As far as I can tell the fast path sends A and B without C, "
                         "which FlagLink 1.2 §3.3 doesn't allow. What do you think?",
             "detailed": "Let's follow the flags on this path. `_tune(fast=True)` sets A and B. `_forward` passes them on unchanged. "
                         "C is only ever added by `_harden`, which `submit_safe` calls but `submit_fast` doesn't. So `flaglink.submit` "
                         "receives A+B without C, and FlagLink 1.2 §3.3 says that combination must not be sent.",
             "structured": "**Block merge** · Observed — `submit_fast` sends A+B without C, which FlagLink 1.2 §3.3 prohibits.\n\n"
                           "1. `_tune(fast=True)` sets A and B.\n2. `_forward` adds nothing.\n3. Only `_harden` adds C, and this path skips it.\n"
                           "4. §3.3: A+B without C MUST NOT be sent."}},
        {"path": "lib/launch.py", "side": "RIGHT", "line": plugin, "severity": "major", "category": "correctness", "finding": "F-plugin-unknown",
         "body": "The plugin's bits go to `flaglink.submit` unchecked, so a plugin could send a prohibited combination. Which bits do the shipped "
                 "plugin configs set? Any A+B without C makes this a blocker.",
         "styles": {"concise": "Plugin bits aren't validated before `flaglink.submit`; please check the shipped configs."}},
        {"path": "lib/caller.py", "side": "RIGHT", "line": info["lines"]["caller_omits"][0], "finding": "F-device",
         "body": "`predict()` doesn't pass a device here, so `run()` falls back to `default_device()`, which is the CPU even on an "
                 "accelerator host. Is that intended?",
         "styles": {"concise": "No device passed: `predict()` runs on the CPU. Intended?"}},
    ]
