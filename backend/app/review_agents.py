"""Which agent runs a review, an issue analysis, a review-learning turn or a background (priority) turn.

A thin layer over agent_prefs for the review features: the action's choice (an AgentConfig) is resolved against the
saved preferences of the feature; the job is tagged for agent_dispatch (`_agent_feature`, `_agent_action`,
`_agent_new`, `_agent_effective`), which records what ran as the job's context["agent_config"] — the receipt the
results show.

Features: "review" (PR agent reviews: single, batch and automatic), "diff" (grouped diff reviews, reviews.py),
"root_cause" (issue / RFC analyses, by hand and automatic), "learning" (review learning: distilling, lesson drafts)
and "background" (PR priority summaries and decisions). Insights' turns through review_priority.run_turn keep their
explicit configuration (no feature).
"""

from __future__ import annotations

from typing import Any

from . import agent_prefs
from .agent_prefs import AgentConfig

__all__ = ["AgentConfig", "clean", "resolve", "safe_resolve", "job_context", "model_choice", "config_of", "job_config"]


def clean(obj: Any) -> dict[str, Any]:
    """An AgentConfig (or a dict of its fields) as a dict of the fields set ("" kept: it clears a preference)."""
    return dict(agent_prefs.config_dict(obj))


def resolve(ctx: Any, feature: str, *, project: str | None = None, session_id: str | None = None, action: Any = None) -> dict[str, Any]:
    """The configuration a turn of `feature` runs with: the action's choice over the saved preferences (of `project`,
    the wiki the turn runs in; default: the request's)."""
    act = clean(action)
    return dict(agent_prefs.resolve(ctx, feature, project=project, session_id=session_id, action=act or None) or {})


def safe_resolve(ctx: Any, feature: str, **kw: Any) -> dict[str, Any] | None:
    """resolve() for a status display: None when it cannot be resolved (no provider, a broken setting)."""
    try:
        return resolve(ctx, feature, **kw)
    except Exception:  # noqa: BLE001 - a status must not fail because of it
        return None


def per_wiki(ctx: Any, feature: str, fallback: str | None) -> list[dict[str, Any]]:
    """What automatic runs of `feature` run with, wiki by wiki: a repository's run happens in its agent wiki when that
    is open, else in `fallback` (the default wiki), and uses that wiki's preferences. One entry per wiki: its id,
    name, the repositories that chose it, `fallback` (it also runs every other repository) and the configuration."""
    from .models import GithubRepoWiki, Workspace

    reg = ctx.workspaces
    if reg is None:
        return []
    with ctx.db.read() as s:
        rows = [(r.repo, r.workspace_id) for r in s.query(GithubRepoWiki) if r.workspace_id in reg.runtimes]
        names = {w.id: w.name for w in s.query(Workspace) if w.name}
    wikis: dict[str, list[str]] = {}
    for repo, w in sorted(rows):
        wikis.setdefault(w, []).append(repo)
    if fallback and fallback in reg.runtimes:
        wikis.setdefault(fallback, [])
    out = []
    for w, repos in wikis.items():
        rt = reg.runtimes[w]
        out.append({"workspace_id": w, "name": names.get(w) or rt.root.name, "repos": repos,
                    "fallback": w == fallback, "agent_config": safe_resolve(ctx, feature, project=w)})
    return sorted(out, key=lambda x: (not x["fallback"], x["name"]))


def job_context(feature: str, action: Any = None, *, new: bool = False, effective: dict[str, Any] | None = None) -> dict[str, Any]:
    """The context tags agent_dispatch reads to pick and record the agent of a job."""
    out: dict[str, Any] = {"_agent_feature": feature, "_agent_action": clean(action)}
    if new:
        out["_agent_new"] = True
    if effective is not None:
        out["_agent_effective"] = dict(effective)
    return out


def model_choice(cfg: dict[str, Any]) -> dict[str, Any]:
    """provider / model / variant of a configuration as ModelChoiceIn's fields."""
    return {k: cfg.get(k) for k in ("provider", "model", "variant") if cfg.get(k)}


def config_of(context_json: str | None) -> dict[str, Any] | None:
    """What a job ran with, from its context: the dispatch's record, else what it was started with."""
    import json

    try:
        c = json.loads(context_json or "{}")
    except ValueError:
        return None
    if not isinstance(c, dict):
        return None
    got = c.get("agent_config") or c.get("_agent_effective")
    return dict(got) if isinstance(got, dict) else None


def job_config(ctx: Any, job_id: str | None) -> dict[str, Any] | None:
    if not job_id:
        return None
    from .models import Job

    with ctx.db.read() as s:
        job = s.get(Job, job_id)
        return config_of(job.context_json) if job else None
