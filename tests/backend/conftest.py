from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from backend.app.config import ProviderConfig, Settings  # noqa: E402
from backend.app.main import create_app  # noqa: E402

FAKES = ROOT / "tests" / "fakes"
TOKEN = "test-access-token-0123456789abcdef"
ORIGIN = "http://testserver"

logging.disable(logging.CRITICAL)


def make_workspace(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=path, check=True)
    subprocess.run(["git", "config", "user.name", "T"], cwd=path, check=True)
    (path / "README.md").write_text("# Repo\n\ncommitted file\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=path, check=True)
    (path / "docs").mkdir(exist_ok=True)
    (path / "docs" / "guide.md").write_text(
        "# Guide\n\n"
        "torch.compile hands the computation to a compiler pipeline.\n\n"
        "## Capture\n\n"
        "TorchDynamo captures **PyTorch** operations while running Python code and forms a graph.\n"
        "AOTAutograd handles forward and backward graphs.\n\n"
        "## Lowering\n\n"
        "TorchInductor converts the graph into device code.\n\n"
        "- item one\n- item two\n\n"
        "```py\nprint('hi')\n```\n",
        encoding="utf-8",
    )


def make_settings(tmp: Path, workspace: Path, *, default_provider: str | None = "opencode", opencode_mode: str = "cli") -> Settings:
    state = tmp / "state"
    return Settings(
        config_path=tmp / "config.toml",
        state_dir=state,
        workspace_root=workspace,
        default_provider=default_provider,
        providers={
            "opencode": ProviderConfig(bin=str(FAKES / "fake-opencode"), mode=opencode_mode),
            "codex": ProviderConfig(bin=str(FAKES / "fake-codex"), sandbox="workspace-write"),
            "antigravity": ProviderConfig(bin=str(FAKES / "fake-agy")),
        },
        access_token=TOKEN,
        server_secret="unit-test-server-secret",
        tmux_history_limit=10000,
        shell="/bin/bash" if Path("/bin/bash").exists() else "/bin/sh",
    )


@pytest.fixture(autouse=True)
def fake_env(tmp_path, monkeypatch):
    state = tmp_path / "fake-agent-state"
    state.mkdir()
    monkeypatch.setenv("FAKE_AGENT_STATE", str(state))
    # background GitHub calls (issue watch, rate-limit probes) would otherwise run the host's logged-in gh, reach
    # GitHub and hold up every app shutdown until they return
    monkeypatch.setenv("PATH", f"{FAKES / 'nogh'}{os.pathsep}{os.environ.get('PATH', '')}")
    codex_home = tmp_path / "codex-home"
    codex_home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.setenv("ANTIGRAVITY_HOME", str(tmp_path / "antigravity-home"))
    # the agent CLIs' global AGENTS.md / config folder, and its copies made for isolated turns (app.instructions)
    from backend.app import instructions

    (tmp_path / "opencode-config").mkdir()
    monkeypatch.setattr(instructions, "opencode_config_dir", lambda: tmp_path / "opencode-config")
    monkeypatch.setattr(instructions, "cache_dir", lambda: tmp_path / "isolation-cache")
    monkeypatch.setattr(instructions, "_claude_md", lambda: tmp_path / "claude-home" / "CLAUDE.md")
    yield state


@pytest.fixture
def workspace(tmp_path) -> Path:
    ws = tmp_path / "wiki"
    make_workspace(ws)
    return ws


@pytest.fixture
def settings(tmp_path, workspace) -> Settings:
    return make_settings(tmp_path, workspace)


class Api:
    """Thin client wrapper: login, CSRF, Origin."""

    def __init__(self, client: httpx.AsyncClient):
        self.c = client
        self.csrf: str | None = None
        self.ws: str | None = None  # X-Workspace for multi-root tests

    async def login(self, token: str = TOKEN):
        r = await self.c.post("/api/v1/auth/login", json={"token": token}, headers={"origin": ORIGIN})
        if r.status_code == 200:
            self.csrf = r.json()["csrf_token"]
        return r

    @property
    def mut(self) -> dict[str, str]:
        h = {"origin": ORIGIN, "x-csrf-token": self.csrf or ""}
        if self.ws:
            h["x-workspace"] = self.ws
        return h

    async def get(self, url, **kw):
        if self.ws:
            kw["headers"] = {"x-workspace": self.ws, **(kw.get("headers") or {})}
        return await self.c.get(url, **kw)

    async def post(self, url, json=None, headers=None, **kw):
        h = {**self.mut, **(headers or {})}
        return await self.c.post(url, json=json, headers=h, **kw)

    async def put(self, url, json=None, headers=None, **kw):
        h = {**self.mut, **(headers or {})}
        return await self.c.put(url, json=json, headers=h, **kw)

    async def patch(self, url, json=None, headers=None, **kw):
        h = {**self.mut, **(headers or {})}
        return await self.c.patch(url, json=json, headers=h, **kw)

    async def delete(self, url, headers=None, **kw):
        h = {**self.mut, **(headers or {})}
        return await self.c.delete(url, headers=h, **kw)

    async def open_doc(self, path="docs/guide.md"):
        r = await self.get("/api/v1/documents/open", params={"path": path})
        assert r.status_code == 200, r.text
        return r.json()

    async def wait_job(self, job_id: str, timeout: float = 30) -> list[dict]:
        async with self.c.stream("GET", f"/api/v1/jobs/{job_id}/events", params={"after": 0}, timeout=timeout) as resp:
            return [json.loads(line[5:]) async for line in resp.aiter_lines() if line.startswith("data:")]

    async def threads(self, doc_id: str):
        r = await self.get(f"/api/v1/documents/{doc_id}/threads")
        assert r.status_code == 200, r.text
        return r.json()


def anchor_for(text: str, quote: str, occurrence: int = 0) -> dict:
    from backend.app.textmodel import build_text_model

    model = build_text_model(text).text
    idx = -1
    for _ in range(occurrence + 1):
        idx = model.index(quote, idx + 1)
    return {"quote": quote, "prefix": model[max(0, idx - 40):idx], "suffix": model[idx + len(quote):idx + len(quote) + 40],
            "start": idx, "end": idx + len(quote), "heading": None}


def fake_conversation(conv: dict, query: str, variables: dict) -> dict:
    """GitHub's answer to the PR Conversation queries (PrConversation: the timeline's first and last items and the
    side column; PrTimeline: a page of the hidden middle) from canned data: `reviews`, `comments` (as GitHub returns
    them), `events` (other timeline nodes, with __typename and createdAt), `pending` and optional `assignees`,
    `milestone`, `closing`, `participants`. Cursors are "c<index>"."""
    from backend.app.github_hub import TIMELINE_HEAD, TIMELINE_TAIL, TIMELINE_PAGE

    def when(n):
        return n.get("createdAt") or n.get("submittedAt") or ((n.get("commit") or {}).get("committedDate")) or ""
    nodes = sorted([{"__typename": "PullRequestReview", "id": f"PRR_{r['databaseId']}", **r} for r in conv.get("reviews") or []]
                   + [{"__typename": "IssueComment", "id": f"IC_{c['databaseId']}", **c} for c in conv.get("comments") or []]
                   + [{"id": f"EV_{i}", **e} for i, e in enumerate(conv.get("events") or [])], key=when)
    if "query PrTimeline" in query:
        start = int(variables["after"][1:]) + 1
        stop = int(variables["before"][1:]) if variables.get("before") else len(nodes)
        page = nodes[start:min(stop, start + TIMELINE_PAGE)]
        return {"repository": {"pullRequest": {"timelineItems": {"nodes": page, "pageInfo": {
            "hasNextPage": start + TIMELINE_PAGE < stop, "endCursor": f"c{start + len(page) - 1}"}}}}}
    n = len(nodes)
    return {"repository": {"pullRequest": {
        "head": {"totalCount": n, "nodes": nodes[:TIMELINE_HEAD], "pageInfo": {"hasNextPage": n > TIMELINE_HEAD, "endCursor": f"c{min(n, TIMELINE_HEAD) - 1}"}},
        "tail": {"nodes": nodes[-TIMELINE_TAIL:], "pageInfo": {"hasPreviousPage": n > TIMELINE_TAIL, "startCursor": f"c{max(0, n - TIMELINE_TAIL)}"}},
        "assignees": {"nodes": conv.get("assignees") or []}, "milestone": conv.get("milestone"),
        "closingIssuesReferences": {"nodes": conv.get("closing") or []},
        "participants": {"totalCount": len(conv.get("participants") or []), "nodes": conv.get("participants") or []},
        "pending": {"nodes": conv.get("pending") or []}}}}


class AppHandle:
    def __init__(self, app, api: Api):
        self.app = app
        self.api = api
        self.ctx = app.state.ctx
        self._stop = None

    async def stop(self) -> None:
        """Shut the app down cleanly (lifespan exit, DB checkpoint) as a server restart would."""
        if self._stop is not None:
            fn, self._stop = self._stop, None
            await fn()


@pytest.fixture
async def running_app(settings):
    """Factory: start the ASGI app (with lifespan) and return a logged-in Api."""
    stack: list = []
    tmuxes: list = []  # each test has its own state dir, hence its own tmux server: stop it afterwards

    async def start(s: Settings | None = None, login: bool = True) -> AppHandle:
        s = s or settings
        app = create_app(s)
        lifespan = app.router.lifespan_context(app)
        await lifespan.__aenter__()
        transport = httpx.ASGITransport(app=app)
        client = httpx.AsyncClient(transport=transport, base_url=ORIGIN, timeout=60)
        api = Api(client)
        if login:
            r = await api.login()
            assert r.status_code == 200, r.text
        handle = AppHandle(app, api)
        tmuxes.append(handle.ctx.terminals.tmux)
        entry = (lifespan, client)
        stack.append(entry)

        async def _stop(entry=entry):
            if entry in stack:
                stack.remove(entry)
            await entry[1].aclose()
            try:
                await entry[0].__aexit__(None, None, None)
            except Exception:
                pass

        handle._stop = _stop
        return handle

    yield start
    for lifespan, client in reversed(stack):
        await client.aclose()
        try:
            await lifespan.__aexit__(None, None, None)
        except Exception:
            pass
    for tmux in tmuxes:
        tmux.kill_server()
        if tmux.exe:  # the "machines" of the fake ssh are this machine: their app tmux server runs here too
            subprocess.run([tmux.exe, "-L", f"{tmux.socket}-r", "kill-server"], capture_output=True, timeout=10)


@pytest.fixture
async def api(running_app) -> Api:
    h = await running_app()
    return h.api


def tmux_available() -> bool:
    return shutil.which("tmux") is not None


requires_tmux = pytest.mark.skipif(not tmux_available(), reason="tmux not installed")
