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


class InvalidOutput(Exception):
    """A handler's result does not satisfy its registry contract (the run fails with INVALID_OUTPUT)."""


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
