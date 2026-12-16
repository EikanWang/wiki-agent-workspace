"""Developer-supplied implementations of the store's typed capability descriptors.

A descriptor (`catalog/*.json`, installed into the store's `capability` table) names its implementation with `impl`.
An implementation is a factory: `descriptor -> run`, where `run(ctx, values)` returns a `NativeResult` exactly like a
handler of a shipped WAW release (a Wait: `resolve(ctx, values, payload)`). Per-site settings are typed input ports,
usually bound to a literal of the graph. Implementations hold no graph, route or answer.
"""

from __future__ import annotations

import importlib
import pkgutil
from typing import Any, Callable

IMPLS: dict[str, Callable[[dict[str, Any]], Callable]] = {}
PROVIDERS: dict[str, Any] = {}
TOOLS: dict[str, Callable] = {}


def impl(name: str) -> Callable:
    def deco(fn: Callable) -> Callable:
        assert name not in IMPLS, name
        IMPLS[name] = fn
        return fn
    return deco


def provider(name: str) -> Callable:
    def deco(cls: Any) -> Any:
        assert name not in PROVIDERS, name
        PROVIDERS[name] = cls
        return cls
    return deco


def is_double(provider: Any) -> bool:
    """A provider implementation (class or instance) that declares itself a deterministic test double (`double =
    True`: local, no network, key or model). Test-fault settings and host faults act only on such a provider; a
    real provider never sees them act."""
    return getattr(provider, "double", False) is True


class RefusedReply(Exception):
    """A provider's answer that is not one reply envelope (a text `outcome` and an object `data`): the call is
    recorded as invalid, and the runtime refuses the reply with this reason and asks again."""


def tool(name: str) -> Callable:
    def deco(fn: Callable) -> Callable:
        assert name not in TOOLS, name
        TOOLS[name] = fn
        return fn
    return deco


def modules() -> list[str]:
    """Every implementation module of this package (one per capability pack, `catalog/<pack>.json`)."""
    return sorted(f"{__name__}.{m.name}" for m in pkgutil.iter_modules(__path__) if not m.name.startswith("_"))


def load() -> dict[str, Any]:
    for m in modules():
        importlib.import_module(m)
    return IMPLS
