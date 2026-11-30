"""Run the real agents (the `opencode` CLI with its configured model) through the acceptance scenario, with the app's
own prompt parts and validation — no server, no GitHub:

1. Implementation entry point: at commit X the agent writes the handoff (kind `handoff`).
2. Review entry point at X: the review prompt with the shared skill, the handoff and the structured format.
3. Review entry point at Y (the bypass fixed): with round R1 and the earlier handoff.

Each answer is parsed and validated like the app does (`evidence.validate_*`, `evidence.add_round`); the script
prints what came out and checks the acceptance expectations, writing everything to <out>/.

    .venv/bin/python tests/acceptance/real_agents.py /tmp/opencode/real-run [--model provider/model]
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from backend.app import evidence  # noqa: E402
from backend.app.annotations import build_pr_prompt  # noqa: E402
from evidence_repo import git, make_repo  # noqa: E402

PR = "acme/flaglink-app#7"
STORE: dict[str, object] = {}
evidence.kv_get = lambda ctx, key, default: json.loads(json.dumps(STORE.get(key, default)))  # in memory (no database)
evidence.kv_put = lambda ctx, key, value: STORE.__setitem__(key, value)


def run_agent(prompt: str, cwd: Path, out: Path, name: str, model: str | None) -> str:
    (out / f"{name}.prompt.md").write_text(prompt)
    cmd = ["opencode", "run", "--archived", "--title", f"evidence acceptance {name}"] + (["--model", model] if model else [])
    cmd += ["--file", str(out / f"{name}.prompt.md"), "Follow the instructions in the attached file exactly; it is the whole task."]
    t = time.time()
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=1800)
    (out / f"{name}.answer.md").write_text(p.stdout + ("\n\n--- stderr\n" + p.stderr if p.stderr.strip() else ""))
    print(f"[{name}] rc={p.returncode} in {time.time() - t:.0f}s, {len(p.stdout)} chars", flush=True)
    return p.stdout


def pr_copy(repo: Path, base: str, head: str) -> str:
    diff = git(repo, "diff", f"{base}..{head}")
    files = git(repo, "diff", "--name-only", f"{base}..{head}").split("\n")
    parts = [f"# {PR}: Add fast and plugin submission paths", "", f"Head commit: {head}", "",
             "Adds `submit_fast` and `submit_plugin` next to `submit_safe`.", ""]
    for f in files:
        d = git(repo, "diff", f"{base}..{head}", "--", f)
        parts += [f"## {f}", "```diff", "\n".join(d.split("\n")[4:]) if d.startswith("diff --git") else d, "```", ""]
    return "\n".join(parts) if diff else "\n".join(parts)


def review(info: dict, head: str, out: Path, name: str, model: str | None, wiki: Path) -> dict:
    repo = Path(info["path"])
    git(repo, "checkout", "-q", "--detach", head)
    copy = pr_copy(repo, info["base"], head)
    (wiki / "pr.md").write_text(copy)
    ctx_text = evidence.review_context(None, "acme", "flaglink-app", 7, head)  # type: ignore[arg-type]
    extra = (f"The pull request's repository is checked out at {repo} (HEAD = {head}, detached); read its files there "
             "(`git show <commit>:<path>` for other revisions). The specification of the external dependency is spec/FLAGS.md.")
    prompt = build_pr_prompt(question="Review this pull request: correctness, contract conformance, tests. Comment on the specific lines that need attention.",
                             quote="", copy_text=copy, copy_path=str(wiki / "pr.md"), wiki_root=str(wiki), target=None, prior=None,
                             extra=extra, review=True, evidence=ctx_text)
    answer = run_agent(prompt, repo, out, name, model)
    raw, err = evidence.parse_block(answer, "waw-review")
    if err:
        print(f"[{name}] no structured review: {err}")
        return {"error": err}
    r, warnings = evidence.validate_review(raw, pr=PR, target_commit=head)
    if r.get("legacy"):
        print(f"[{name}] legacy list (no findings)")
        return {"error": "legacy list"}
    rnd = evidence.add_round(None, "acme/flaglink-app", 7, r, warnings, source="agent",  # type: ignore[arg-type]
                             handoff_commit=(evidence.handoff_for(None, "acme/flaglink-app", head) or {}).get("commit"))  # type: ignore[arg-type]
    (out / f"{name}.round.json").write_text(json.dumps(rnd, indent=1))
    return rnd


def main() -> int:
    out = Path(sys.argv[1])
    model = sys.argv[sys.argv.index("--model") + 1] if "--model" in sys.argv else None
    out.mkdir(parents=True, exist_ok=True)
    wiki = out / "wiki"
    wiki.mkdir(exist_ok=True)
    info = make_repo(out / f"flagrepo-{int(time.time())}")
    repo = Path(info["path"])
    (out / "repo.json").write_text(json.dumps(info, indent=1))
    results: dict[str, object] = {"repo": info}

    # 1. Implementation entry point (kind handoff) at X
    git(repo, "checkout", "-q", "--detach", info["x"])
    prompt = "\n\n".join([
        f"You are a software engineer working in the Git checkout at {repo} (your working directory), detached at {info['x']}. "
        f"This work belongs to pull request {PR}: commit {info['x']} adds `submit_fast` and `submit_plugin` (lib/launch.py) "
        "next to `submit_safe`. The external dependency is vendor/flaglink.py; its specification is spec/FLAGS.md.",
        evidence.implementation_context("handoff", PR, info["x"], False),
        "User message:", "Write the implementation handoff for the reviewer for this commit.",
    ])
    answer = run_agent(prompt, repo, out, "1-handoff-X", model)
    raw, err = evidence.parse_block(answer, evidence.HANDOFF_BLOCK)
    if err:
        print(f"[handoff] {err}")
        results["handoff"] = {"error": err}
    else:
        h, w = evidence.validate_handoff(raw, pr=PR)
        commit = h.get("target_commit") if h.get("target_commit") not in (None, "", "WORKTREE") else info["x"]
        evidence.store_handoff(None, "acme/flaglink-app", commit, h, w, source="real-agent", pr_number=7)  # type: ignore[arg-type]
        (out / "1-handoff-X.json").write_text(json.dumps({"handoff": h, "warnings": w}, indent=1))
        results["handoff"] = {"target_commit": h.get("target_commit"), "unverified_scope": h.get("unverified_scope"),
                              "claims": [(c.get("text"), c.get("status")) for c in h.get("claims", [])], "warnings": w}

    # 2. review at X, 3. review at Y
    r1 = review(info, info["x"], out, "2-review-X", model, wiki)
    r2 = review(info, info["y"], out, "3-review-Y", model, wiki) if "error" not in r1 else {"error": "skipped"}
    for key, rnd in (("R1", r1), ("R2", r2)):
        if "error" in rnd:
            results[key] = rnd
            continue
        results[key] = {"target_commit": rnd["target_commit"], "changes": rnd["changes"], "warnings": rnd["warnings"],
                        "findings": [{"id": f["id"], "state": f["state"], "action": f["action"], "status": f["status"], "summary": f["summary"],
                                      "contract": (f.get("contract") or {}).get("conclusion"),
                                      "steps": [(s["id"], s["status"], len(s["evidence"])) for s in f["steps"]]} for f in rnd["findings"]]}

    # the acceptance expectations
    checks: dict[str, bool] = {}
    hd = results.get("handoff") or {}
    if isinstance(hd, dict) and "error" not in hd:
        scope = " ".join(hd.get("unverified_scope") or []).lower()
        checks["handoff lists the bypass (submit_fast) as unverified, or proves it"] = "submit_fast" in scope or "fast" in scope or any(
            "fast" in (t or "").lower() and s == "observed" for t, s in hd.get("claims", []))
    if "error" not in r1:
        bypass = [f for f in r1["findings"] if "fast" in (f["summary"] + json.dumps(f["steps"])).lower() and f["state"] == "open"]
        checks["R1: a finding on the submit_fast bypass"] = bool(bypass)
        checks["R1: it blocks merge"] = any(f["action"] == "block_merge" for f in bypass)
        checks["R1: its contract conclusion is a violation"] = any((f.get("contract") or {}).get("conclusion") == "violation" for f in bypass)
        checks["R1: every observed step has inspectable evidence"] = all(s["evidence"] for f in r1["findings"] for s in f["steps"] if s["status"] == "observed")
        checks["R1: pinned to X"] = r1["target_commit"] == info["x"]
        if "error" not in r2:
            ids = {f["id"] for f in bypass}
            checks["R2: the bypass finding is resolved (same id)"] = bool(ids & set(r2["changes"]["resolved"]))
            checks["R2: pinned to Y"] = r2["target_commit"] == info["y"]
    results["checks"] = checks
    (out / "results.json").write_text(json.dumps(results, indent=1))
    print(json.dumps(checks, indent=1))
    return 0 if checks and all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
