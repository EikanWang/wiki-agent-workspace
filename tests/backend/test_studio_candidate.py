"""`scripts/studio-candidate.sh` against a running WAW server (as on the installed service): the three stores get the
same catalog, a reset goes through the server (which keeps serving the re-created store), and only
`<state>/agent-studio/` is written."""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from backend.app.studio import remote

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "studio-candidate.sh"
TOKEN = "candidate-test-token-0123456789abcdef"


def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _env(cfg: Path) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("WAW_", "STUDIO_"))}
    return env | {"WAW_CONFIG": str(cfg)}


def _script(env: dict, *args: str) -> str:
    r = subprocess.run(["bash", str(SCRIPT), *args], cwd=REPO, env=env, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


def _server(tmp: Path):
    port = _port()
    (tmp / "workspace").mkdir()
    cfg = tmp / "config.toml"
    cfg.write_text(f"""[server]
bind = "127.0.0.1"
port = {port}
state_dir = "{tmp / 'state'}"

[workspace]
root = "{tmp / 'workspace'}"

[auth]
access_token = "{TOKEN}"
server_secret = "candidate-test-secret-0123456789abcdef"
""")
    env = _env(cfg)
    proc = subprocess.Popen([sys.executable, "-m", "backend.app.cli", "--config", str(cfg), "serve"], cwd=REPO,
                            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    for _ in range(120):
        try:
            urllib.request.urlopen(url + "/api/v1/health", timeout=1)
            break
        except OSError:
            time.sleep(0.5)
    return proc, url, env


def test_candidate_stores_on_a_running_server_share_one_catalog_and_reset_through_it(tmp_path):
    proc, url, env = _server(tmp_path)
    try:
        before = {p.relative_to(tmp_path / "state") for p in (tmp_path / "state").rglob("*")}
        _script(env, "stores")
        with remote.Remote(url, TOKEN) as r:
            packs = {s: r.call("GET", f"/studio/stores/{s}/packs") for s in ("author-wiki", "author-perf", "diagnostic")}
            assert {json.dumps(p, sort_keys=True) for p in packs.values()} == {json.dumps(packs["author-wiki"], sort_keys=True)}
            assert [p["pack"] for p in packs["author-wiki"]["packs"]] == packs["author-wiki"]["available"]
            first = r.call("GET", "/studio/stores/author-wiki")["store"]
            r.call("POST", "/studio/stores/author-wiki/projects", {"name": "Trial", "requestId": "t1"})
            assert len(r.call("GET", "/studio/stores/author-wiki/projects")["projects"]) == 1
        assert "exists" in _script(env, "stores")
        _script(env, "reset", "author-wiki")
        with remote.Remote(url, TOKEN) as r:
            st = r.call("GET", "/studio/stores/author-wiki")
            assert st["ready"] and st["store"] != first
            assert r.call("GET", "/studio/stores/author-wiki/projects")["projects"] == []
            assert r.call("GET", "/studio/stores/author-wiki/packs") == packs["author-wiki"]
            r.call("POST", "/studio/stores/author-wiki/projects", {"name": "Again", "requestId": "t2"})
        status = _script(env, "status")
        assert "(running;" in status and "author-perf projects: {\"projects\": []}" in status
        after = {p.relative_to(tmp_path / "state") for p in (tmp_path / "state").rglob("*")}
        assert {p for p in after - before if p.parts[0] != "agent-studio"} <= {Path("server.log")}
    finally:
        proc.terminate()
        proc.wait(30)
