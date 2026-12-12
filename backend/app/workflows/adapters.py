"""The adapter contracts the runtime and handlers use. Fixtures (fixtures.py) and live integrations (live.py) give the
same contracts, so a workflow runs the same way on scripted data and on real services."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Any, Protocol


class TransientError(Exception):
    """An infrastructure failure (network, a job that did not report, a missing or invalid measurement): the node is
    tried again within the same iteration and logical operation, up to the runtime's retry budget."""


class MeasurementError(TransientError):
    """A measurement is missing or invalid (no samples, a zero baseline, a configuration that does not match)."""


class AmbiguousEffect(Exception):
    """The provider cannot say whether an earlier attempt's external write happened (the run blocks with
    `effect_unknown` instead of repeating the write)."""


class InvalidOutput(Exception):
    """A handler's result does not satisfy its registry contract (the run fails with `invalid_output`)."""


class Clock(Protocol):
    def now(self) -> dt.datetime: ...


class SystemClock:
    def now(self) -> dt.datetime:
        return dt.datetime.now(dt.timezone.utc)


class ToolHandle(Protocol):
    async def call(self, tool: str, args: dict[str, Any]) -> Any: ...


class ModelAdapter(Protocol):
    async def invoke(self, request: dict[str, Any], tools: ToolHandle) -> dict[str, Any]:
        """One invocation of a role: `request` is what the role is given (instructions, Skill, data, tools, memory);
        answers {"outcome": str, "data": {...}, "memory": optional note}. Tool calls go through `tools`."""
        ...


class SourceStore(Protocol):
    async def search(self, query: str, collections: list[str]) -> list[dict[str, Any]]:
        """[{sourceRef, revision, title, snippet}] — the latest revision of each matching source."""
        ...

    async def read(self, source_ref: str, revision: int | str | None = None) -> dict[str, Any]:
        """{sourceRef, revision, latestRevision, text, scope}; raises KeyError for an unknown source or revision."""
        ...


class BenchRunner(Protocol):
    async def device(self) -> dict[str, Any]: ...

    async def measure(self, repository: str, commit: str, workloads: list[dict[str, Any]], samples: int,
                      settings: dict[str, str]) -> dict[str, dict[str, Any]]:
        """{workload id: {"samples": [...], "artifact": id}}; raises MeasurementError."""
        ...

    async def correctness(self, repository: str, commit: str) -> dict[str, Any]:
        """{"passed": bool, "results": [...]}"""
        ...

    async def profile(self, repository: str, commit: str, workloads: list[dict[str, Any]]) -> dict[str, Any]:
        """{"artifact": id, "signals": [Signal]}"""
        ...

    async def read_artifact(self, artifact: str) -> dict[str, Any]: ...

    # reference@4 (perf4.py): trusted jobs bound to what was requested; `key` is the logical operation's job key
    async def run_job(self, req: dict[str, Any]) -> dict[str, Any]:
        """One measurement job. req: {phase: baseline|candidate|merge, providerAccount, repositoryId, commit, configId,
        device, settings, samples, workloads: [workload records], correctness: bool, key}. Returns the complete job
        record {measurementId (unique per job), phase, commit, configId, device, settings, workloads: {id: {samples}},
        correctness: {passed, suites} | None, artifact}; raises MeasurementError (transient)."""
        ...

    async def profile_job(self, req: dict[str, Any]) -> dict[str, Any]:
        """req: {providerAccount, repositoryId, commit, configId, device, workloads, key}. Returns {profileId, commit,
        artifact, source (the scoped source snapshot artifact), hotspots: [{id, kind, timeUs, sharePct, location}]}."""
        ...

    async def build_candidate(self, req: dict[str, Any]) -> dict[str, Any]:
        """Materialize a submitted patch on its base in an isolated workspace (no PR credentials). req:
        {providerAccount, repositoryId, base, patch, key}; returns {head, branch}."""
        ...

    async def submit_patch(self, req: dict[str, Any]) -> dict[str, Any]:
        """Store an implementation agent's patch. req: {runId, op, binding, attempt, reservationId, planId, base,
        diff}; returns {patchRef}."""
        ...

    async def patch_info(self, ref: str) -> dict[str, Any] | None:
        """The submission record of a patch reference (runId, op, reservationId, planId, base…), or None."""
        ...


class GitHubAdapter(Protocol):
    async def create_pr(self, repository: str, base: str, head: str, title: str, body: str, key: str) -> dict[str, Any]:
        """Opens a PR; `key` is the logical operation's idempotency key (recorded in the PR so it can be found again)."""
        ...

    async def find_pr(self, repository: str, key: str) -> dict[str, Any] | None:
        """The PR an earlier attempt of the same logical operation opened, if any (reconciliation before a retry)."""
        ...

    async def get_pr(self, repository: str, pr: int) -> dict[str, Any]:
        """{"id", "state": open|merged|closed, "head", "base", "mergedCommit"} — the merge adapter's source of truth."""
        ...

    # reference@4 (perf4.py): addressed by provider account and immutable repository id; `key` is the durable intent
    # key of the write (recorded with it so `find_*` can reconcile it; raise AmbiguousEffect when that is unsafe)
    async def branch_head(self, account: str, repository_id: str, branch: str) -> str:
        """The commit the branch points at now."""
        ...

    async def open_pr(self, req: dict[str, Any]) -> dict[str, Any]:
        """req: {providerAccount, repositoryId, kind: root_cause|optimization, base, baseCommit, head, title, body,
        key}; returns {id, url}."""
        ...

    async def find_pr_by_key(self, account: str, repository_id: str, key: str) -> dict[str, Any] | None: ...

    async def link_prs(self, req: dict[str, Any]) -> dict[str, Any]:
        """req: {providerAccount, repositoryId, rootCausePr, optimizationPr, validationId, key}; returns {linkId}."""
        ...

    async def find_link(self, account: str, repository_id: str, key: str) -> dict[str, Any] | None: ...

    async def record_check(self, req: dict[str, Any]) -> dict[str, Any]:
        """The required check on an exact tuple. req: {providerAccount, repositoryId, prId, head, base, baseCommit,
        validationId, configDigest, workloadSet, conclusion, key}; returns {checkId, seq (provider order)}."""
        ...

    async def find_check(self, account: str, repository_id: str, key: str) -> dict[str, Any] | None: ...

    async def pr_state(self, account: str, repository_id: str, pr_id: str) -> dict[str, Any]:
        """The confirmed provider state: {id, repositoryId, repository, state: open|merged|closed, base, baseCommit,
        head, mergedHead, mergedCommit, mergeSeq, mergeAuthorized, checks: [{head, base, baseCommit, validationId,
        conclusion, seq}]}; raises KeyError for an unknown PR."""
        ...


class Publisher(Protocol):
    async def publish(self, run_id: str, content: dict[str, Any], key: str) -> dict[str, Any]: ...

    async def find(self, key: str) -> dict[str, Any] | None: ...


@dataclass
class Adapters:
    mode: str  # fixture | live
    model: ModelAdapter
    sources: SourceStore | None = None
    bench: BenchRunner | None = None
    github: GitHubAdapter | None = None
    publisher: Publisher | None = None
    clock: Clock = field(default_factory=SystemClock)
    label: str = ""  # shown in the UI ("fixture: wiki main", "live")
    world: Any = None  # fixtures: the synthetic world (sources, fake GitHub…) for test assertions and UI controls
