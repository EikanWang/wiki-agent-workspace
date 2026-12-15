"""A project's raw external observations (`observation`): rows an operator records for a domain adapter to read,
for example a synthetic provider's reported state or a measurement device's samples. Runs never write them; an
adapter reads the latest row of a kind (by `installed_seq`) as the current external state, so appending a row is
how an operator changes what the outside world reports. A row is immutable: the same id again must be identical."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from .service import bad, canonical, conflict, receipt, require_cap, strip_key, tick

OBS_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:#@/-]{0,79}")
OBS_KIND = re.compile(r"[a-z][a-z0-9_]{0,39}")


def add_observations(db, actor: str, project: str, body: dict[str, Any]) -> dict[str, Any]:
    """Append rows {id, kind, body} to the project's observations in one transaction."""
    require_cap(db, actor, project, "admin")

    def make():
        rows = body.get("rows")
        if not isinstance(rows, list) or not rows:
            raise bad("rows is a non-empty list", location="rows")
        out = []
        seq = tick(db)
        for i, r in enumerate(rows):
            if not (isinstance(r, dict) and isinstance(r.get("id"), str) and OBS_ID.fullmatch(r["id"])
                    and isinstance(r.get("kind"), str) and OBS_KIND.fullmatch(r["kind"])
                    and isinstance(r.get("body"), dict)):
                raise bad("a row is {id, kind, body: object}", location=f"rows[{i}]")
            text = canonical(r["body"])
            dg = hashlib.sha256(text.encode()).hexdigest()
            have = db.execute("SELECT kind, digest FROM observation WHERE project_id=? AND obs_id=?",
                              (project, r["id"])).fetchone()
            if have is not None:
                if (have[0], have[1]) != (r["kind"], dg):
                    raise conflict(f"observation {r['id']} exists with another body", "observation_conflict")
                continue
            db.execute("INSERT INTO observation(project_id,obs_id,kind,body,digest,installed_seq) VALUES(?,?,?,?,?,?)",
                       (project, r["id"], r["kind"], text, dg, seq))
            out.append({"id": r["id"], "kind": r["kind"], "sha256": dg})
        return {"added": out, "seq": seq}
    return receipt(db, actor, "observations", body.get("requestId"), {"project": project, **strip_key(body)}, make)


def list_observations(db, actor: str, project: str, kind: str | None = None) -> dict[str, Any]:
    require_cap(db, actor, project, "read")
    return {"observations": rows(db, project, kind)}


def rows(db, project: str, kind: str | None = None) -> list[dict[str, Any]]:
    """Every observation of a project (of one kind), oldest first: {id, kind, body, sha256, seq}."""
    q = "SELECT * FROM observation WHERE project_id=?" + (" AND kind=?" if kind else "") + \
        " ORDER BY installed_seq, obs_id"
    return [{"id": r["obs_id"], "kind": r["kind"], "body": json.loads(r["body"]), "sha256": r["digest"],
             "seq": r["installed_seq"]} for r in db.execute(q, (project, kind) if kind else (project,))]


def overlay(overrides: Any) -> list[dict[str, Any]]:
    """The simulated observation rows a branch run was launched with (its fork overrides)."""
    return list(overrides.get("observations") or []) if isinstance(overrides, dict) and "slots" in overrides else []


def visible(db, project: str, run: str, kind: str | None = None) -> list[dict[str, Any]]:
    """The observations a run reads: the project's rows, then the simulated rows of the branches it descends from
    (the oldest branch first, so the run's own fork overrides are the newest). A simulated row is marked
    `simulated` with the branch run that owns it; the project's rows never change."""
    out = rows(db, project, kind)
    chain, r = [], run
    while r:
        o = db.execute("SELECT parent_run, overrides FROM branch_origin WHERE child_run=?", (r,)).fetchone()
        if o is None:
            break
        chain.append((r, json.loads(o["overrides"])))
        r = o["parent_run"]
    for owner, ov in reversed(chain):
        for x in overlay(ov):
            if kind is None or x["kind"] == kind:
                out.append({"id": x["id"], "kind": x["kind"], "body": x["body"], "seq": None, "simulated": True,
                            "branch": owner, "sha256": hashlib.sha256(canonical(x["body"]).encode()).hexdigest()})
    return out


def check_rows(rows_: Any, location: str = "rows") -> list[dict[str, Any]]:
    """Validate observation rows {id, kind, body: object}; the rows."""
    if not isinstance(rows_, list):
        raise bad("a list of observation rows", location=location)
    for i, r in enumerate(rows_):
        if not (isinstance(r, dict) and set(r) == {"id", "kind", "body"} and isinstance(r["id"], str)
                and OBS_ID.fullmatch(r["id"]) and isinstance(r["kind"], str) and OBS_KIND.fullmatch(r["kind"])
                and isinstance(r["body"], dict)):
            raise bad("a row is {id, kind, body: object}", location=f"{location}[{i}]")
    return rows_
