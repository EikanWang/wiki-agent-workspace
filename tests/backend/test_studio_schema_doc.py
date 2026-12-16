"""docs/SCHEMA.md ("Agent Studio stores") must describe every table and column of the Studio ledger (001-009)."""
import re
import sqlite3

from backend.app.studio import store
from conftest import ROOT

DOC = ROOT / "docs" / "SCHEMA.md"


def test_every_studio_ledger_table_and_column_is_documented(tmp_path):
    path = tmp_path / "s.sqlite3"
    store.initialize(path)
    text = DOC.read_text("utf-8")
    part = text[text.index("## Agent Studio stores"):]
    sections = {m.group(1): m.start() for m in re.finditer(r"^### `([a-z_]+)`", part, re.M)}
    scripts = "".join(p.read_text() for p in sorted((store.ROOT / "migrations").glob("*.sql")))
    db = sqlite3.connect(path)
    head = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    # a rebuild creates a table under a temporary name and renames it: only the tables at head are documented
    tables = ["schema_migration", *[t for t in re.findall(r"CREATE TABLE (\w+)", scripts) if t in head]]
    missing = []
    for t in tables:
        if t not in sections:
            missing.append(f"table {t}")
            continue
        start = sections[t]
        section = part[start:min([p for p in sections.values() if p > start] + [len(part)])]
        missing += [f"{t}.{c[1]}" for c in db.execute(f"PRAGMA table_info({t})") if f"`{c[1]}`" not in section]
    assert not missing, "undocumented in docs/SCHEMA.md: " + ", ".join(missing)
