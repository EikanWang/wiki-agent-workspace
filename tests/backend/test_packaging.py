"""The package (pyproject.toml) holds all of backend/: every module and every data file the app reads at run time
(migrations, Agent Studio's catalog, the built-in skills, workflow templates…), as setuptools finds them."""

import fnmatch
import subprocess
import tomllib
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[2]


def test_every_file_of_the_backend_is_in_the_package():
    cfg = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["tool"]["setuptools"]
    assert isinstance(cfg["packages"], dict), "list the packages with [tool.setuptools.packages.find], not by hand"
    find, data = cfg["packages"]["find"], cfg["package-data"]["*"]
    assert find.get("namespaces", True), "the data-only folders are namespace packages"
    files = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "backend"], cwd=ROOT, capture_output=True,
                           text=True, check=True).stdout.splitlines()
    assert "backend/app/studio/migrations/001_catalog.sql" in files and "backend/migrations/script.py.mako" in files
    left_out = []
    for f in map(PurePosixPath, files):
        package = ".".join(f.parent.parts)
        found = (not any("." in p for p in f.parent.parts) and any(fnmatch.fnmatch(package, i) for i in find["include"])
                 and not any(fnmatch.fnmatch(package, x) for x in find.get("exclude", [])))
        if not found or f.suffix != ".py" and not any(fnmatch.fnmatch(f.name, p) for p in data):
            left_out.append(str(f))
    assert not left_out, f"not in the package (see [tool.setuptools.package-data] in pyproject.toml): {left_out}"
