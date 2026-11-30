"""A small Git repository for the evidence-review acceptance cases (no build needed).

Mock specification `spec/FLAGS.md` (FlagLink 1.2): A, B, C, B+C and A+B+C are allowed; A+B is explicitly prohibited.
Internal helper names are unrelated to the specification (`_tune`, `_harden`, `prime`, `_emit`).

* base   — `launch.submit_safe` goes through the wrapper `_harden`, which adds C → A+B+C at the boundary.
* X      — the PR adds `launch.submit_fast`, which bypasses the wrapper and passes only A+B (prohibited), and
           `launch.submit_plugin`, whose bits come from a plugin config (unknown at the boundary).
* Y      — fixes the bypass: `submit_fast` goes through `_harden` too.

It also holds the other acceptance cases: the cross-file device fallback (A omits an argument → B takes the fallback
branch → C selects the wrong device), an unordered collection whose caller relies on its order, two flags that jointly
control an outcome, and a first call that sets cache state.

    python tests/acceptance/evidence_repo.py <dir>   # creates the repository and prints its commits (JSON)
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

SPEC = """# FlagLink 1.2 — submission flags

## 3.1 Flags
`A` (accumulate), `B` (bypass cache), `C` (checked mode) are bits of the `flags` argument of `flaglink.submit`.

## 3.2 Allowed combinations
A submission MAY carry: A, B, C, B+C, or A+B+C.

## 3.3 Prohibited combinations
A submission MUST NOT carry A+B without C: accumulating while bypassing the cache is undefined unless checked mode
is on. Implementations are not required to reject it.
"""

FLAGLINK = '''"""The external dependency (FlagLink 1.2 client): the API boundary."""

A, B, C = 1, 2, 4


def submit(payload: bytes, flags: int) -> str:
    """Submit with a combination of A, B, C (see spec/FLAGS.md). The signature accepts any int."""
    return f"ok:{flags}"
'''

HELPERS = '''"""Internal helpers (names unrelated to the specification)."""

from vendor.flaglink import A, B, C


def _tune(fast: bool) -> int:
    bits = A
    if fast:
        bits |= B
    return bits


def _harden(bits: int) -> int:
    """Wrapper: always turns on checked mode."""
    return bits | C


def _forward(bits: int) -> int:
    """Pass-through wrapper: forwards the bits unchanged."""
    return bits
'''

LAUNCH_BASE = '''"""Submission paths."""

from lib.helpers import _forward, _harden, _tune
from vendor.flaglink import submit


def submit_safe(payload: bytes) -> str:
    bits = _tune(fast=True)
    return submit(payload, _harden(bits))
'''

LAUNCH_X = LAUNCH_BASE + '''

def submit_fast(payload: bytes) -> str:
    bits = _tune(fast=True)
    return submit(payload, _forward(bits))


def submit_plugin(payload: bytes, plugin_bits: int) -> str:
    return submit(payload, plugin_bits)
'''

LAUNCH_Y = LAUNCH_X.replace("    return submit(payload, _forward(bits))", "    return submit(payload, _harden(bits))")

DEVICE = '''"""Cross-file device selection."""

from lib.config import default_device


def run(x, device=None):
    if device is None:
        device = default_device()
    return f"{x}@{device}"
'''

CONFIG = '''"""Configuration."""

_cache = {}


def default_device():
    return "cpu"


def warm(mode):
    _cache["mode"] = mode


def pick(precise: bool, fused: bool) -> str:
    if precise and fused:
        return "slow-path"
    return "fast-path"


def kernel():
    return "tiled" if _cache.get("mode") == "big" else "naive"
'''

CALLER = '''"""Caller of the A step: omits the device argument."""

from lib.device import run


def predict(x):
    return run(x)
'''

REGISTRY = '''"""Internal module: returns the registered names. No order is promised."""

_names = {"beta", "alpha", "gamma"}


def names():
    """The registered names (a collection; no order is guaranteed)."""
    return list(sorted(_names))
'''

PICK_FIRST = '''"""Caller that relies on the order of registry.names()."""

from lib.registry import names


def primary():
    return names()[0]
'''

TESTS = '''from vendor.flaglink import A, B, C


def test_rejects_a_b():
    from lib.launch import submit_fast
    assert submit_fast(b"x") == f"ok:{A | B | C}"
'''


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def line_of(text: str, needle: str, nth: int = 0) -> int:
    """One-based line number of the nth line containing needle."""
    hits = [i + 1 for i, ln in enumerate(text.split("\n")) if needle in ln]
    return hits[nth]


def make_repo(root: Path) -> dict:
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "dev@example.com")
    git(root, "config", "user.name", "Dev")
    files = {"spec/FLAGS.md": SPEC, "vendor/__init__.py": "", "vendor/flaglink.py": FLAGLINK, "lib/__init__.py": "",
             "lib/helpers.py": HELPERS, "lib/launch.py": LAUNCH_BASE, "lib/device.py": DEVICE, "lib/config.py": CONFIG,
             "lib/caller.py": CALLER, "lib/registry.py": REGISTRY, "lib/pick_first.py": PICK_FIRST}
    for p, t in files.items():
        (root / p).parent.mkdir(parents=True, exist_ok=True)
        (root / p).write_text(t)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base: safe submission path")
    base = git(root, "rev-parse", "HEAD")
    git(root, "checkout", "-q", "-b", "pr")
    (root / "lib/launch.py").write_text(LAUNCH_X)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "X: add the fast and plugin submission paths")
    x = git(root, "rev-parse", "HEAD")
    (root / "lib/launch.py").write_text(LAUNCH_Y)
    (root / "tests").mkdir(exist_ok=True)
    (root / "tests/test_launch.py").write_text(TESTS)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "Y: route the fast path through the wrapper")
    y = git(root, "rev-parse", "HEAD")
    git(root, "checkout", "-q", "--detach", x)
    lines = {
        "spec_prohibit": [line_of(SPEC, "## 3.3"), line_of(SPEC, "MUST NOT")],
        "spec_allowed": [line_of(SPEC, "## 3.2"), line_of(SPEC, "MAY carry")],
        "tune_b": [line_of(HELPERS, "if fast:"), line_of(HELPERS, "bits |= B")],
        "tune_a": [line_of(HELPERS, "bits = A"), line_of(HELPERS, "bits = A")],
        "harden": [line_of(HELPERS, "def _harden"), line_of(HELPERS, "return bits | C")],
        "forward": [line_of(HELPERS, "def _forward"), line_of(HELPERS, "return bits", 2)],
        "safe_call": [line_of(LAUNCH_X, "submit(payload, _harden(bits))"), line_of(LAUNCH_X, "submit(payload, _harden(bits))")],
        "fast_call": [line_of(LAUNCH_X, "_forward(bits))"), line_of(LAUNCH_X, "_forward(bits))")],
        "fast_call_y": [line_of(LAUNCH_Y, "def submit_fast") + 2, line_of(LAUNCH_Y, "def submit_fast") + 2],
        "plugin_call": [line_of(LAUNCH_X, "submit(payload, plugin_bits)"), line_of(LAUNCH_X, "submit(payload, plugin_bits)")],
        "boundary": [line_of(FLAGLINK, "def submit"), line_of(FLAGLINK, "return f")],
        "caller_omits": [line_of(CALLER, "return run(x)"), line_of(CALLER, "return run(x)")],
        "fallback": [line_of(DEVICE, "if device is None"), line_of(DEVICE, "device = default_device()")],
        "wrong_device": [line_of(CONFIG, "def default_device"), line_of(CONFIG, 'return "cpu"')],
        "unordered": [line_of(REGISTRY, "def names"), line_of(REGISTRY, "return list")],
        "relies_order": [line_of(PICK_FIRST, "names()[0]"), line_of(PICK_FIRST, "names()[0]")],
        "two_flags": [line_of(CONFIG, "if precise and fused"), line_of(CONFIG, 'return "slow-path"')],
        "cache_set": [line_of(CONFIG, "def warm"), line_of(CONFIG, '_cache["mode"] = mode')],
        "cache_read": [line_of(CONFIG, "def kernel"), line_of(CONFIG, 'return "tiled"')],
    }
    return {"path": str(root), "base": base, "x": x, "y": y, "lines": lines}


if __name__ == "__main__":
    print(json.dumps(make_repo(Path(sys.argv[1])), indent=1))
