"""The typed read view of the core ledger that domain packs may use (`World.ledger`).

A pack never queries the core tables (`run_meta`, `input_version`, `wait_admission`, `local_artifact`) itself: it asks
this accessor, so a change of the core schema stays inside the host. A pack's own domain tables (migration 007,
beside `local_artifact`) stay the pack's.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class InputVersion:
    """An immutable run input version (`input_version`)."""
    id: str
    value: Any


@dataclass(frozen=True)
class Admission:
    """A Wait admission receipt (`wait_admission`): its kind (approval | answer), state, admitted body and the run
    (invocation) whose Wait admitted it, with that run's root."""
    id: str
    kind: str
    state: str
    body: dict[str, Any]
    run: str
    root: str


class RunLedger:
    def __init__(self, host: Any):
        self.host = host

    def launcher(self, run: str) -> str | None:
        """The principal that launched the root run `run`."""
        row = self.host.session.read(lambda db: db.execute("SELECT actor FROM run_meta WHERE run_id=?",
                                                           (run,)).fetchone())
        return row[0] if row else None

    def launch_inputs(self, run: str) -> dict[str, InputVersion]:
        """The input versions the root run `run` was launched with, by port (launch options left out)."""
        def read(db):
            row = db.execute("SELECT inputs FROM run_meta WHERE run_id=?", (run,)).fetchone()
            out = {}
            for port, vid in (json.loads(row[0]) if row else {}).items():
                iv = _version(db, vid) if isinstance(vid, str) else None
                if iv is not None:
                    out[port] = iv
            return out
        return self.host.session.read(read)

    def input_version(self, ver_id: Any) -> InputVersion | None:
        return self.host.session.read(_version, ver_id) if isinstance(ver_id, str) else None

    def admission(self, adm_id: Any, *, tree: str) -> Admission | None:
        """The admission receipt `adm_id` when a Wait of the run tree rooted at `tree` admitted it; a receipt of any
        other run (another launch of the same workflow included) is None."""
        if not isinstance(adm_id, str):
            return None
        row = self.host.session.read(lambda db: db.execute(
            "SELECT a.adm_id, a.kind, a.state, a.body, a.run_id, coalesce(r.root_id, a.run_id) FROM wait_admission a "
            "LEFT JOIN wf_runs r ON r.id=a.run_id WHERE a.adm_id=?", (adm_id,)).fetchone())
        if row is None or row[5] != tree:
            return None
        return Admission(row[0], row[1], row[2], json.loads(row[3]), row[4], row[5])

    def artifact_operation(self, artifact_id: str) -> str | None:
        """The operation that sealed a host-held artifact (`world.artifacts`)."""
        row = self.host.session.read(lambda db: db.execute("SELECT op_id FROM local_artifact WHERE artifact_id=?",
                                                           (artifact_id,)).fetchone())
        return row[0] if row else None


def _version(db, ver_id: str) -> InputVersion | None:
    row = db.execute("SELECT ver_id, value FROM input_version WHERE ver_id=?", (ver_id,)).fetchone()
    return InputVersion(row[0], json.loads(row[1])) if row else None
