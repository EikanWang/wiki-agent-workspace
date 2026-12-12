"""Native workflows (graph schema 3 and 4): typed data nodes, typed ports and data versions on the one scheduler.

    types.py     the compiled type format, the value checker, visibility and the fixture metadata translator
    packages.py  the Skill package loader (package identity, loader receipts)
    registry.py  native registry releases: typed handler contracts, roles, projections, manifest and digest
    grammar.py   the closed schema 3 / 4 validator
    runtime.py   start and step of a native run (data versions, pins, the Agent leaf at the adapter boundary)
    profile.py   the profile demonstration releases profile-demo@1 / @2 and their fixtures (synthetic data)
"""
