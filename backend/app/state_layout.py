"""What the app keeps in its state directory (`[server] state_dir`): every file and folder it makes there, with its
kind. The backup (backup.py) archives the `data` entries and a restore replaces exactly those; neither touches the
rest, nor anything else found in the state directory (it is not the app's). The table "What the backup holds" in
docs/OPERATIONS.md shows this list, and tests/backend/test_state_layout.py checks that every path the code builds
under the state directory is in it.

A path is relative to the state directory; a `<…>` part of a name stands for any name (`<store>`: an Agent Studio
store's)."""

from __future__ import annotations

import re
from dataclasses import dataclass

DATA = "data"  # the app's own records, not made again by themselves: in the backup; a restore replaces them
CACHE = "cache"  # made again when needed
WORK = "work"  # agents' and jobs' working folders, temporary folders
RUNTIME = "runtime"  # files of the running server
SECRET = "secret"  # tokens and keys
PRIVATE = "private"  # AI Radar's People: the owner's private monitoring
FEATURE = "feature"  # Repo Insights / AI Radar data (their `data_dir` setting can move it elsewhere)
KINDS = (DATA, CACHE, WORK, RUNTIME, SECRET, PRIVATE, FEATURE)
STORE = "agent-studio/<store>.sqlite3"
PACKAGES = STORE + ".packages"  # a store's materialised Skill revisions: put aside when the store is restored
STORE_NAME = r"[a-z0-9][a-z0-9_-]{0,47}"  # studio.store.STORE_NAME


@dataclass(frozen=True)
class Entry:
    path: str
    kind: str
    folder: bool = True

    @property
    def in_backup(self) -> bool:
        return self.kind == DATA

    @property
    def on_restore(self) -> str:
        if self.kind == DATA:
            return "replaced"
        return "moved aside with its store" if self.path == PACKAGES else "kept"


LAYOUT: tuple[Entry, ...] = (
    Entry("workspace.sqlite3", DATA, folder=False),
    Entry("snapshots", DATA),
    Entry(STORE, DATA, folder=False),
    Entry(STORE + ".skill-packages", DATA),
    Entry("agent-systems/skills", DATA),
    Entry("skill-library", DATA),
    Entry("skill-packages", DATA),
    Entry("workflow-answers", DATA),
    Entry("ssh/known_hosts", DATA, folder=False),
    Entry(STORE + ".principals.json", SECRET, folder=False),
    Entry(STORE + ".secrets", SECRET),
    Entry("insights-secrets.json", SECRET, folder=False),
    Entry("github-signin.json", SECRET, folder=False),
    Entry("radar-people", PRIVATE),
    Entry("insights", FEATURE),
    Entry("radar", FEATURE),
    Entry(PACKAGES, CACHE),
    Entry("agent-studio/manifests", CACHE),
    Entry("search", CACHE),
    Entry("renders", CACHE),
    Entry("lo-profiles", CACHE),
    Entry("github-cache", CACHE),
    Entry("cache", CACHE),
    Entry("node", CACHE),  # (Node.js that scripts/install.sh downloads when there is none, in the default state directory)
    Entry("agent-systems/runs", WORK),
    Entry("task-forces", WORK),
    Entry("workflow-sandbox", WORK),
    Entry("workflow-bench", WORK),
    Entry("workflow-effects", WORK),
    Entry("dev", WORK),
    Entry("bench", WORK),
    Entry("previews", WORK),
    Entry("priority-work", WORK),
    Entry("insights-work", WORK),
    Entry("machines/chat", WORK),
    Entry("machines/logs", WORK),
    Entry("export-<id>", WORK),
    Entry("restore-<id>", WORK),
    Entry("before-restore-<time>-<id>", WORK),
    Entry("ssh/cm", RUNTIME),
    Entry("server.log", RUNTIME, folder=False),
    Entry("<service>.pid", RUNTIME, folder=False),
    Entry("tmux-socket", RUNTIME, folder=False),
    Entry("tmux.conf", RUNTIME, folder=False),
    Entry("github-rate.json", RUNTIME, folder=False),
    Entry("github-rate.lock", RUNTIME, folder=False),
)
BACKUP: tuple[Entry, ...] = tuple(e for e in LAYOUT if e.in_backup)


def _part(name: str) -> re.Pattern[str]:
    return re.compile("".join(f"({STORE_NAME})" if p == "<store>" else "[^/]+" if p.startswith("<") else re.escape(p)
                              for p in re.split(r"(<[a-z]+>)", name) if p))


_PARTS = [(e, [_part(p) for p in e.path.split("/")]) for e in LAYOUT]


def find(rel: str) -> tuple[Entry, str] | None:
    """The entry a path relative to the state directory is (or lies in), with that entry's own path as it is there
    (`agent-studio/a.sqlite3.secrets/KEY` → the stores' secrets, `agent-studio/a.sqlite3.secrets`); None for a path
    the app does not make, or for a folder that only holds entries (`agent-studio`)."""
    parts = rel.split("/")
    best, depth = None, 0
    for e, pats in _PARTS:
        if (len(parts) == len(pats) or e.folder and len(parts) > len(pats)) and len(pats) > depth \
                and all(p.fullmatch(x) for p, x in zip(pats, parts)):
            best, depth = (e, "/".join(parts[:len(pats)])), len(pats)
    return best


def holds_entries(rel: str, kind: str | None = None) -> bool:
    """Whether a path relative to the state directory is a folder that only holds entries (`agent-studio`, `ssh`): with
    `kind`, entries of that kind among them (`agent-systems` holds data, `machines` does not)."""
    parts = rel.split("/")
    return any(len(parts) < len(pats) and (kind is None or e.kind == kind) and all(p.fullmatch(x) for p, x in zip(pats, parts))
               for e, pats in _PARTS)
