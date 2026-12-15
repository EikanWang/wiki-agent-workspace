"""M0 diagnostic and store administration: `python -m backend.app.studio --help`."""

import argparse
import json
import sqlite3
import sys

from . import probe, probe_server, store


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m backend.app.studio")
    p.add_argument("--store", help="store name under <state>/agent-studio (default: WAW_STUDIO_STORE or 'default')")
    p.add_argument("--db", help="explicit store file (overrides --store)")
    sub = p.add_subparsers(dest="command", required=True)
    for name in ("doctor", "migrate", "seed", "init", "status", "path", "reset"):
        sub.add_parser(name)
    sub.add_parser("serve-probe").add_argument("--port", type=int, default=0)
    item = sub.add_parser("enqueue")
    item.add_argument("--key", required=True)
    item.add_argument("--value", type=int, required=True)
    sub.add_parser("read").add_argument("id")
    args = p.parse_args(argv)
    from pathlib import Path
    path = Path(args.db).resolve() if args.db else (store.store_path(args.store) if args.store else store.DB)
    c = args.command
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
    else:
        store.status(path)
        data = probe.enqueue(args.key, args.value, path) if c == "enqueue" else probe.get_run(args.id, path)
    print(json.dumps(data))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, sqlite3.Error, OSError, KeyError) as exc:
        sys.exit("startup or command failed: " + str(exc))
