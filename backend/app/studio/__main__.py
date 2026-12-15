"""M0 diagnostic and store administration: `python -m backend.app.studio --help`."""

import argparse
import json
import sqlite3
import sys

from ..errors import ApiError
from . import probe, probe_server, store


def _admin(c, args, path):
    from . import service

    store.status(path)
    s, owner = service.Session(path), service.OWNER
    if c == "packs":
        return {"packs": s.read(service.installed_packs), "available": service.available_packs()}
    if c == "install-pack":
        return s.write(service.install_packs, owner, args.packs)
    if c == "projects":
        return {"projects": s.read(service.list_projects, owner)}
    if args.add:
        rows = json.loads(open(args.add, encoding="utf-8").read())
        body = rows if isinstance(rows, dict) else {"rows": rows}
        return s.write(service.add_sources, owner, args.project, body)
    return s.read(service.sources, owner, args.project)


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m backend.app.studio")
    p.add_argument("--store", help="store name under <state>/agent-studio (default: WAW_STUDIO_STORE or 'default')")
    p.add_argument("--db", help="explicit store file (overrides --store)")
    p.add_argument("--server", metavar="URL", help="send stores/status/init/reset/packs/install-pack/projects/sources to "
                   "this running WAW server ('auto': the configured one); use it whenever the server is running")
    sub = p.add_subparsers(dest="command", required=True)
    for name in ("doctor", "migrate", "seed", "init", "status", "path", "reset"):
        sub.add_parser(name)
    sub.add_parser("serve-probe").add_argument("--port", type=int, default=0)
    item = sub.add_parser("enqueue")
    item.add_argument("--key", required=True)
    item.add_argument("--value", type=int, required=True)
    sub.add_parser("read").add_argument("id")
    sub.add_parser("stores", help="every store under <state>/agent-studio and its status")
    sub.add_parser("packs", help="installed and available capability packs")
    sub.add_parser("install-pack", help="install capability packs of this build").add_argument("packs", nargs="+")
    sub.add_parser("projects")
    src = sub.add_parser("sources", help="list, or append to, a project's local read-only source collection")
    src.add_argument("--project", required=True)
    src.add_argument("--add", help="a JSON file: a list of {path, revision, scope, text, label?} rows (or {rows})")
    man = sub.add_parser("manifest", help="write the frozen build and catalog manifests and print their digests")
    man.add_argument("--out", required=True)
    man.add_argument("--dist", help="the UI build to include (default: none)")
    args = p.parse_args(argv)
    from pathlib import Path
    path = Path(args.db).resolve() if args.db else (store.store_path(args.store) if args.store else store.default_db())
    c = args.command
    if args.server:
        from ..config import load_settings
        from . import remote
        settings = load_settings()
        url = args.server
        if url == "auto":
            host = "127.0.0.1" if settings.bind in ("0.0.0.0", "::", "") else settings.bind
            url = f"http://{host}:{settings.port}"
        print(json.dumps(remote.run(url, settings.access_token, c, args.store or settings.studio_store, args)))
        return
    if c == "serve-probe":
        return probe_server.serve(args.port, path)
    if c == "doctor":
        data = dict(store.doctor(), db=str(path))
    elif c == "path":
        data = {"db": str(path), "exists": path.exists()}
    elif c == "reset":
        data = store.reset(path)
    elif c == "migrate":
        data = store.migrate(path)
    elif c == "seed":
        data = store.seed(path)
    elif c == "init":
        data = store.initialize(path)
    elif c == "status":
        data = store.status(path)
    elif c == "stores":
        root = store.store_path("default").parent
        data = {"root": str(root), "stores": [dict(store.status(f), name=f.stem) for f in sorted(root.glob("*.sqlite3"))]}
    elif c == "manifest":
        from . import manifest
        data = manifest.write(Path(args.out).resolve(), Path(args.dist).resolve() if args.dist else None)
    elif c in ("packs", "install-pack", "projects", "sources"):
        data = _admin(c, args, path)
    else:
        store.status(path)
        data = probe.enqueue(args.key, args.value, path) if c == "enqueue" else probe.get_run(args.id, path)
    print(json.dumps(data))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, sqlite3.Error, OSError, KeyError, ApiError) as exc:
        sys.exit("startup or command failed: " + str(exc))
