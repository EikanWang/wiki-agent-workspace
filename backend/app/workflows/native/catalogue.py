"""The fixture catalogue of every native release: the profile demo, the latency canvas and the composition fixtures
behind one interface (the same one `fixtures4` gives the schema-2 templates).

A named fixture is a workflow with its inputs and its expected result. Every release also has a generic fixture world
(`release:<name>`): a run of an authored graph with explicit inputs, the release's scripted model and no named row.
"""

from __future__ import annotations

import copy
from types import ModuleType
from typing import Any

from ..adapters import Adapters
from ..fixtures import World
from . import canvas, composition, profile
from .registry import NativeRegistry

MODULES: tuple[ModuleType, ...] = (profile, canvas, composition)
FIXTURES: dict[str, dict[str, Any]] = {k: v for m in MODULES for k, v in m.FIXTURES.items()}
# template id → (title, registry release)
TEMPLATES: dict[str, tuple[str, str]] = {k: v for m in MODULES for k, v in m.TEMPLATES.items()}
GENERIC = "release:"


def releases() -> dict[str, NativeRegistry]:
    return {k: v for m in MODULES for k, v in m.releases().items()}


def release_names() -> set[str]:
    return {r for m in MODULES for r in m.RELEASES}


def generic(release: str) -> str:
    return GENERIC + release


def _mod(name: str) -> ModuleType:
    for m in MODULES:
        if name in m.FIXTURES or (name.startswith(GENERIC) and name[len(GENERIC):] in m.RELEASES):
            return m
    raise KeyError(f"no fixture {name!r}")


def known(name: str) -> bool:
    return name in FIXTURES or (name.startswith(GENERIC) and name[len(GENERIC):] in release_names())


def serves(name: str, release: str) -> bool:
    """Whether the fixture world `name` is one of `release` (its handlers and scripted model are that release's). A
    release the host derived is served by the worlds of the shipped release it started from."""
    return known(name) and release in _mod(name).RELEASES


def for_workflow(wf_id: str) -> list[str]:
    return [k for k, v in FIXTURES.items() if v["workflow"] == wf_id]


def make_world(name: str, world_json: dict[str, Any] | None = None) -> World:
    return _mod(name).make_world(name, world_json)


def adapters_for(name: str, world: World) -> Adapters:
    return _mod(name).adapters_for(name, world)


def inputs_for(name: str) -> dict[str, Any]:
    return copy.deepcopy(_mod(name).inputs_for(name)) if name in FIXTURES else {}


def definition_for(name: str) -> dict[str, Any]:
    """The definition of a fixture or of a template id."""
    for m in MODULES:
        if name in m.FIXTURES or name in m.TEMPLATES:
            return m.definition_for(name)
    raise KeyError(f"no fixture or template {name!r}")


def dependencies(name: str) -> list[dict[str, Any]]:
    """The definitions the workflow of a fixture or template calls (callees first): installed with it."""
    for m in MODULES:
        if name in m.FIXTURES or name in m.TEMPLATES:
            return m.dependencies(name) if hasattr(m, "dependencies") else []
    return []


def install_dependencies(engine: Any, name: str) -> list[str]:
    """Store the definitions a fixture's or template's workflow calls, at exactly the revisions it names."""
    from . import dependencies as deps

    return [f"{d['id']}@{d['revision']}" for d in dependencies(name)
            if deps.install(engine.db, engine.releases, engine.resolver, d, "template")]


def actions(name: str) -> list[str]:
    return []


def start_fixture(engine: Any, name: str, definition: dict[str, Any] | None = None, *, autopilot: bool = True,
                  world: World | None = None, inputs: dict[str, Any] | None = None,
                  values: dict[str, str] | None = None) -> str:
    world = world or make_world(name)
    d = definition or definition_for(name)
    if name in FIXTURES and definition is None:
        install_dependencies(engine, name)
    return engine.start(d, inputs if inputs is not None else inputs_for(name), mode="fixture", fixture=name,
                        adapters=adapters_for(name, world), adapter_spec={"fixture": name}, autopilot=autopilot,
                        values=values)


async def run_fixture(engine: Any, name: str, definition: dict[str, Any] | None = None, **kw: Any) -> str:
    rid = start_fixture(engine, name, definition, **kw)
    await engine.drive(rid)
    return rid
