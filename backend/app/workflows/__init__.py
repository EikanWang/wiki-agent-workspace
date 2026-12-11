"""Workflows: versioned, declarative graphs (agents, deterministic tasks, waits, bounded loops) run by one durable executor.

A workflow definition (schema in `definition.py`, docs/WORKFLOWS.md) is a closed JSON format: `agent`, `task`, `wait`,
`loop` and `end` nodes whose `handler` names a registry entry (`registry.py`). The registry declares each handler's
typed inputs and writable fields, its outcomes and its role (agents) or execution identity (tasks); a canvas instance
may use only what it declares. Every run pins one immutable revision with the handler, role and Skill revisions it
resolved, and the executor (`engine.py`) drives it: it validates each result against the registry, commits the
accepted state patch together with the route in one conditional update, and schedules the next node. Agents return
registered outcomes and data; they never choose nodes, the definition, their identity or the budget.

Roles are isolated (`isolation.py`): each agent invocation gets its role's instructions, its pinned Skill revision,
its own memory and only its tools, every Skill load and tool call is checked in code, and handoffs are built from
named, schema-validated fields (content is untrusted data, never instructions).

Two reference workflows use the same engine: wiki evidence review (`wiki.py`) and kernel performance optimization
(`perf.py`). Their fixtures (`fixtures.py`: scripted models, a versioned source store, a fake benchmark runner and
GitHub, a controllable clock) run without credentials or hardware; `live.py` gives the same adapter contracts over
the app's agents, the wiki folders, configured benchmark commands and the GitHub CLI.
"""
