"""Domain packs reach the core ledger only through the host's typed accessor (`World.ledger`): no pack implementation
(beside the core pack's own) names a core table in SQL. The packs' own domain tables (`source_doc`, `observation`,
`merge_receipt` of migration 007) stay the packs'."""

import re
from pathlib import Path

from backend.app.studio import store

IMPLS = Path(store.ROOT) / "impls"
CREATE = re.compile(r"CREATE TABLE (\w+)")


def tables(names):
    return {t for p in sorted((Path(store.ROOT) / "migrations").glob("*.sql")) if p.name[:3] in names
            for t in CREATE.findall(p.read_text())}


def test_packs_query_no_core_table():
    domain = {"source_doc", "observation", "merge_receipt"}
    core = tables({f"{i:03d}" for i in range(1, 8)}) - domain | {"wf_run", "wf_step", "wf_transition", "wf_wait"}
    assert {"run_meta", "input_version", "wait_admission", "local_artifact"} <= core and domain <= tables({"007"})
    sql = re.compile(r"\b(?:FROM|JOIN|INTO|UPDATE)\s+(\w+)", re.I)
    found = {(p.name, t) for p in IMPLS.glob("*.py") if p.name not in ("core.py", "expr.py", "__init__.py")
             for t in sql.findall(p.read_text()) if t in core}
    assert found == set()
