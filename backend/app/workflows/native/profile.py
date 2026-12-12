"""The profile demonstration (requirements V7, fixtures/profile): the native releases `profile-demo@1` and `@2`, their
three handlers, the scripted Analyst model, the private trace resolver and the fixture catalogue.

Everything here is SYNTHETIC DATA. The two releases are translated from the fixture registry metadata shipped in
`profile/registry-{1,2}.json` (byte-identical to the requirement package, pinned by SHA-256 below). They bind the
same reviewed Skill package (`profile/packages/profile-analyst`, registered as `profile.analyst@1`) and the same
scripted model; they differ only in the explicit projection the trusted `profile.project` task applies for the
consumer `analyze.profile` (`requiredIds` [bandwidth] → [bandwidth, l2_hit]).

    profile.project   task   source: KernelProfile → view: AnalystView   (validates the full record, then copies the
                             latency and the declared item fields of the pinned counter IDs, in selection order)
    profile.analyze   agent  profile: AnalystView, goalUs: LatencyUs → analysis: Analysis   (role profile.analyst)
    profile.finish    end    analysis: Analysis → analysis: Analysis, status completed
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path
from typing import Any

from ..adapters import Adapters
from ..fixtures import T0, World
from ..isolation import Denied
from .registry import NativeHandler, NativeRegistry, NativeResult, NativeRole, Port, Rejected
from .types import check, field_of, resolve, translate

DIR = Path(__file__).resolve().parent / "profile"
PACKAGES = DIR / "packages"
FAMILY = "profile-demo"
WORKFLOW = "profile-analysis"
# The fixture registry metadata, verified byte for byte against the requirement package before translation.
METADATA = {
    "profile-demo@1": ("registry-1.json", "6d7a547bdd5eabb41b17a8f52443b72da9348f3d04d0390580b65d90579a6157"),
    "profile-demo@2": ("registry-2.json", "7c829d460995ae4d53a934c85f09af16594a3e5d78bd2e03ab0f4c2bcfec5188"),
}
RELEASES = tuple(METADATA)
TEMPLATES = {WORKFLOW: ("Profile analysis (native, schema 4)", "profile-demo@1")}
UNITS_PERCENT = "%"
UNITS_BANDWIDTH = "GB/s"
ANALYST_INSTRUCTIONS = ("You are the profile analyst of a local fixture. Compare the measured latency with the goal using "
                        "only the data of this invocation, and answer with the JSON object requested.")
# The private synthetic trace: the resolver returns these bytes only to a principal with reviewer visibility.
# (`fixture/trace-8` is a second synthetic trace, so an example can be re-pointed at another registered reference.)
TRACES = {("fixture/trace-7", 1): (b"test-trace-7", "text/plain"), ("fixture/trace-8", 1): (b"test-trace-8", "text/plain")}


# --------------------------------------------------------------------------- the artifact resolver
class FixtureArtifacts:
    """Registered artifact references (digest computed at registration) and who may read them."""

    def __init__(self, items: dict[tuple[str, int], tuple[bytes, str]], readers: tuple[str, ...] = ("reviewer",)):
        self._bytes = {k: v[0] for k, v in items.items()}
        self.items = {k: {"ref": k[0], "version": k[1], "sha256": hashlib.sha256(v[0]).hexdigest(), "size": len(v[0]),
                          "mediaType": v[1]} for k, v in items.items()}
        self.readers = readers

    def manifest(self) -> dict[str, Any]:
        return {f"{r}@{v}": {"sha256": m["sha256"], "size": m["size"], "readers": list(self.readers)}
                for (r, v), m in sorted(self.items.items())}

    def known(self, ref: str, version: int) -> dict[str, Any] | None:
        return self.items.get((ref, version))

    def _allowed(self, visibilities: tuple[str, ...]) -> None:
        if not set(self.readers) & set(visibilities):
            raise Denied("the artifact is restricted to " + ", ".join(self.readers))

    def metadata(self, ref: str, version: int, visibilities: tuple[str, ...]) -> dict[str, Any]:
        self._allowed(visibilities)
        m = self.known(ref, version)
        if m is None:
            raise KeyError(f"{ref}@{version}")
        return dict(m)

    def read(self, ref: str, version: int, visibilities: tuple[str, ...]) -> bytes:
        self._allowed(visibilities)
        if (ref, version) not in self._bytes:
            raise KeyError(f"{ref}@{version}")
        return self._bytes[(ref, version)]


# --------------------------------------------------------------------------- the projection (preview = dispatch)
def sample_rules(value: Any) -> list[dict[str, Any]]:
    """The sample's own range rules: a percentage within 0–100, a non-negative bandwidth."""
    out = []
    for c in (value.get("counters") if isinstance(value, dict) else None) or []:
        if not isinstance(c, dict) or not isinstance(c.get("value"), (int, float)) or isinstance(c.get("value"), bool):
            continue
        v, p = c["value"], f"counters[id={c.get('id')}].value"
        if not math.isfinite(v):
            continue
        if c.get("unit") == UNITS_PERCENT and not 0 <= v <= 100:
            out.append({"path": p, "code": "out_of_range", "message": f"a percentage is within 0–100, not {v!r}"})
        if c.get("unit") == UNITS_BANDWIDTH and v < 0:
            out.append({"path": p, "code": "out_of_range", "message": f"a bandwidth is not negative ({v!r})"})
    return out


def project(reg: NativeRegistry, value: Any, config: dict[str, Any], source_type: str = "KernelProfile",
            target_type: str = "AnalystView") -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """The projected view of a full record (None and the diagnostics when the record or the selection is invalid).

    The full record is checked against its type first (unknown fields, duplicate IDs, unknown units, nonfinite
    values…) and the sample rules; then the `include` fields are copied: a keyed collection keeps only the rows whose
    key is in `requiredIds`, in selection order (never by position), with only `itemFields`. A selected ID the
    record lacks is an error; no field or row is ever added implicitly."""
    diags = check(value, {"ref": source_type}, reg.types) + (sample_rules(value) if isinstance(value, dict) else [])
    if diags:
        return None, diags
    src = resolve({"ref": source_type}, reg.types)
    out: dict[str, Any] = {}
    for fid in config["include"]:
        f = field_of(src, fid)
        if f is None or f.get("visibility", "public") != "public":
            diags.append({"path": fid, "code": "not_projectable", "message": f"{fid!r} is not a public field of {source_type}"})
            continue
        t = resolve(f["type"], reg.types)
        if fid not in value:
            continue
        if t.get("kind") == "collection":
            key = t["key"]
            item = resolve(t["item"], reg.types)
            hidden = [k for k in config["itemFields"]
                      if (field_of(item, k) or {}).get("visibility", "public") != "public"]
            if hidden:  # a row field above public visibility is never copied into the projected view
                diags += [{"path": f"{fid}[].{k}", "code": "not_projectable",
                           "message": f"{k!r} is not a public field of the rows of {fid}"} for k in hidden]
                continue
            rows = {r[key]: r for r in value[fid]}
            sel = []
            for want in config["requiredIds"]:
                if want not in rows:
                    diags.append({"path": f"{fid}[{key}={want}]", "code": "missing_selected_id",
                                  "message": f"the selected {key} {want!r} is absent from {fid} "
                                             f"(present: {', '.join(rows) or 'none'})"})
                    continue
                sel.append({k: copy.deepcopy(rows[want][k]) for k in config["itemFields"] if k in rows[want]})
            out[fid] = sel
        else:
            out[fid] = copy.deepcopy(value[fid])
    if diags:
        return None, diags
    bad = check(out, {"ref": target_type}, reg.types)
    return (None, bad) if bad else (out, [])


# --------------------------------------------------------------------------- the handlers
def _project_run(ctx: Any, values: dict[str, Any]) -> NativeResult:
    h = ctx.handler
    view, diags = project(ctx.registry, values["source"], h.config)
    if view is None:
        first = diags[0]
        raise Rejected("invalid_input", f"source.{first['path']}: {first['message']}" if first["path"] else first["message"],
                       [dict(d, path=f"source.{d['path']}" if d["path"] else "source") for d in diags])
    rows = view.get("counters") or []
    return NativeResult("done", {"view": view}, note=f"projected {len(rows)} counter(s): {', '.join(r['id'] for r in rows)}",
                        decision={"requiredIds": list(h.config["requiredIds"]), "include": list(h.config["include"]),
                                  "itemFields": list(h.config["itemFields"])})


def _analyze_check(ctx: Any, values: dict[str, Any], data: Any) -> list[str]:
    if not isinstance(data, dict) or set(data) != {"analysis"}:
        return ["the data is one object {analysis}"]
    return [f"{d['path']}: {d['message']}" for d in check(data["analysis"], {"ref": "Analysis"}, ctx.registry.types, "analysis")]


def _analyze_run(ctx: Any, values: dict[str, Any], data: dict[str, Any]) -> NativeResult:
    a = data["analysis"]
    return NativeResult("done", {"analysis": a}, note=f"gap {a['gapUs']} µs; used {', '.join(a['usedIds']) or 'none'}")


def _finish_run(ctx: Any, values: dict[str, Any]) -> NativeResult:
    return NativeResult("end", {"analysis": copy.deepcopy(values["analysis"])}, status="completed", note="completed")


def build_release(name: str) -> NativeRegistry:
    """The release `name` translated from its fixture metadata (verified against the pinned SHA-256 first)."""
    fname, sha = METADATA[name]
    raw = (DIR / fname).read_bytes()
    got = hashlib.sha256(raw).hexdigest()
    if got != sha:
        raise ValueError(f"{fname}: SHA-256 {got}, expected {sha} (the fixture metadata changed)")
    meta = json.loads(raw)
    if meta["release"] != name:
        raise ValueError(f"{fname} declares {meta['release']}, not {name}")
    leaf = meta["leaf"]
    reg = NativeRegistry(name, translate(meta["types"]), mode=meta["mode"], model=dict(meta["model"]), family=FAMILY)
    reg.metadata = {"file": fname, "sha256": got, "translatedFrom": "fixture registry metadata"}
    reg.packages.register(leaf["skill"], PACKAGES / leaf["package"])
    reg.artifacts = FixtureArtifacts(TRACES)
    proj = meta["projection"]
    if proj["handler"] != "profile.project":
        raise ValueError(f"{fname}: projection.handler must be profile.project")
    reg.add(NativeHandler(
        "profile.project", "task", "Project the profile",
        "Validates the full KernelProfile and copies the latency and the declared item fields of the pinned counter "
        "IDs, in selection order (the registered projection for analyze.profile).",
        inputs={"source": Port("KernelProfile")}, outputs={"view": Port("AnalystView")}, outcomes={"done": ("view",)},
        run=_project_run, trusted=True, preview=project,
        config={"target": proj["target"], "include": list(proj["include"]), "requiredIds": list(proj["requiredIds"]),
                "itemFields": list(proj["itemFields"])}))
    reg.add(NativeHandler(
        "profile.analyze", "agent", "Analyse the profile",
        "The bound Analyst leaf: compares the visible latency with the goal (the reply is checked against Analysis).",
        inputs={"profile": Port("AnalystView"), "goalUs": Port("LatencyUs")}, outputs={"analysis": Port("Analysis")},
        outcomes={"done": ("analysis",)}, run=_analyze_run, check=_analyze_check,
        role=NativeRole(leaf["role"], "Profile analyst", ANALYST_INSTRUCTIONS, leaf["skill"], leaf["model"],
                        tuple(leaf.get("grants") or ()))))
    reg.add(NativeHandler(
        "profile.finish", "end", "Finish", "Returns the analysis with status completed.",
        inputs={"analysis": Port("Analysis")}, outputs={"analysis": Port("Analysis")}, outcomes={"end": ("analysis",)},
        run=_finish_run, statuses=("completed",)))
    return reg


def releases() -> dict[str, NativeRegistry]:
    return {name: build_release(name) for name in METADATA}


# --------------------------------------------------------------------------- the scripted model
class ScriptedAnalyst:
    """scripted@1: only the model response is scripted. It answers from the data it was actually given."""

    def __init__(self, world: World):
        self.world = world

    async def invoke(self, request: dict[str, Any], tools: Any) -> dict[str, Any]:
        self.world.data["modelCalls"] = self.world.data.get("modelCalls", 0) + 1
        self.world.changed()
        data = request["data"]
        prof = data["profile"]
        return {"outcome": "done", "data": {"analysis": {"gapUs": prof["latencyUs"] - data["goalUs"],
                                                         "usedIds": [c["id"] for c in prof["counters"]]}}}


# --------------------------------------------------------------------------- the fixture catalogue
def _load(name: str) -> Any:
    return json.loads((DIR / name).read_text("utf-8"))


FIXTURES: dict[str, dict[str, Any]] = {
    "profile-initial": {"workflow": WORKFLOW, "title": "Profile · initial input (bandwidth, occupancy)",
                        "file": "input-initial.json", "expected": {"status": "completed", "exitReason": None}},
    "profile-expanded": {"workflow": WORKFLOW, "title": "Profile · expanded input (+ L2 hit rate)",
                         "file": "input-expanded.json", "expected": {"status": "completed", "exitReason": None}},
    "profile-reordered": {"workflow": WORKFLOW, "title": "Profile · reordered rows", "file": "input-reordered.json",
                          "expected": {"status": "completed", "exitReason": None}},
}
# The five profile rows (fixtures/profile/README.md): workflow revision × input → the expected result.
ROWS: dict[str, dict[str, Any]] = {
    "A+initial": {"revision": "A", "fixture": "profile-initial", "expected": "A"},
    "A+expanded": {"revision": "A", "fixture": "profile-expanded", "expected": "A"},
    "B+expanded": {"revision": "B", "fixture": "profile-expanded", "expected": "B"},
    "B+reordered": {"revision": "B", "fixture": "profile-reordered", "expected": "B"},
    "B+initial": {"revision": "B", "fixture": "profile-initial", "expected": None, "error": "invalid_input",
                  "missing": "counters[id=l2_hit]"},
}


def definition_for(_name: str = "", revision: str = "A") -> dict[str, Any]:
    """The workflow of a fixture or of the template (they all run `profile-analysis`), at revision A or B."""
    return _load(f"workflow-{revision}.json")


def expected(revision: str) -> dict[str, Any]:
    return _load(f"expected-{revision}.json")


def inputs_for(name: str) -> dict[str, Any]:
    return _load(FIXTURES[name]["file"]) if name in FIXTURES else {}


def make_world(name: str, world_json: dict[str, Any] | None = None) -> World:
    return World(world_json if world_json is not None else {"kind": "profile", "variant": name, "clock": T0, "modelCalls": 0})


def adapters_for(name: str, world: World) -> Adapters:
    return Adapters(mode="fixture", model=ScriptedAnalyst(world), clock=world.clock, label=f"fixture: {name}", world=world)


def actions(name: str) -> list[str]:
    return []


def start_fixture(engine: Any, name: str, definition: dict[str, Any] | None = None, *, autopilot: bool = True,
                  world: World | None = None, inputs: dict[str, Any] | None = None,
                  values: dict[str, str] | None = None) -> str:
    world = world or make_world(name)
    d = definition or definition_for(name)
    return engine.start(d, inputs if inputs is not None else inputs_for(name), mode="fixture", fixture=name,
                        adapters=adapters_for(name, world), adapter_spec={"fixture": name}, autopilot=autopilot,
                        values=values)


async def run_fixture(engine: Any, name: str, definition: dict[str, Any] | None = None, **kw: Any) -> str:
    rid = start_fixture(engine, name, definition, **kw)
    await engine.drive(rid)
    return rid


async def run_row(engine: Any, row: str) -> str:
    """One of the five profile rows through the real executor."""
    r = ROWS[row]
    return await run_fixture(engine, r["fixture"], definition_for(revision=r["revision"]))
