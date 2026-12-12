"""The reference@4 fixtures (docs/WORKFLOWS.md §Fixtures): one catalogue over the Wiki and performance fixture worlds.

Everything here is SYNTHETIC DATA. Each fixture module (`fixtures_wiki4`, `fixtures_perf4`) supplies its worlds,
scripted adapters, seeded inputs and the definition a fixture runs (the shipped template, or a documented edit of it);
this module starts and drives them through the real executor.

    python -m backend.app.workflows run-fixtures      # every fixture through the executor, with a summary
"""

from __future__ import annotations

from types import ModuleType
from typing import Any

from . import fixtures_perf4, fixtures_wiki4
from .adapters import Adapters
from .fixtures import TEMPLATES_DIR, SimulatedCrash, World, autopilot_drive, template

__all__ = ["FIXTURES", "TEMPLATES_DIR", "SimulatedCrash", "World", "act", "actions", "adapters_for", "autopilot_drive", "definition_for",
           "inputs_for", "make_world", "run_fixture", "start_fixture", "template"]

MODULES: tuple[ModuleType, ...] = (fixtures_wiki4, fixtures_perf4)
FIXTURES: dict[str, dict[str, Any]] = {k: v for m in MODULES for k, v in m.FIXTURES.items()}


def _mod(name: str) -> ModuleType:
    for m in MODULES:
        if name in m.FIXTURES:
            return m
    raise KeyError(f"no fixture {name!r}")


def make_world(name: str, world_json: dict[str, Any] | None = None) -> World:
    return _mod(name).make_world(name, world_json)


def adapters_for(name: str, world: World) -> Adapters:
    return _mod(name).adapters_for(name, world)


def inputs_for(name: str) -> dict[str, Any]:
    return _mod(name).inputs_for(name)


def definition_for(name: str) -> dict[str, Any]:
    return _mod(name).definition_for(name)


GENERIC_ACTIONS = ("advance_clock", "continue")


def actions(name: str) -> list[str]:
    """The synthetic-world controls a run of this fixture offers (the run view's buttons; POST /runs/{id}/fixture)."""
    m = _mod(name)
    own = list(m.actions(name)) if hasattr(m, "actions") else []
    return own + [a for a in GENERIC_ACTIONS if a not in own]


async def act(engine, rid: str, world: World, action: str, name: str) -> Any:
    """Perform one of the fixture's own actions (actions(name) minus the generic ones) on its synthetic world."""
    m = _mod(name)
    if not hasattr(m, "act"):
        raise KeyError(f"the fixture {name} has no action {action!r}")
    return await m.act(engine, rid, world, action)


def start_fixture(engine, name: str, definition: dict[str, Any] | None = None, *, autopilot: bool = True,
                  world: World | None = None, inputs: dict[str, Any] | None = None) -> str:
    fx = FIXTURES[name]
    world = world or make_world(name)
    d = definition or definition_for(name)
    if d.get("id") != fx["workflow"]:
        raise ValueError(f"fixture {name} runs {fx['workflow']}, not {d.get('id')}")
    return engine.start(d, inputs if inputs is not None else inputs_for(name), mode="fixture", fixture=name,
                        adapters=adapters_for(name, world), adapter_spec={"fixture": name}, autopilot=autopilot)


async def run_fixture(engine, name: str, definition: dict[str, Any] | None = None, **kw: Any) -> str:
    rid = start_fixture(engine, name, definition, **kw)
    await autopilot_drive(engine, rid)
    return rid
