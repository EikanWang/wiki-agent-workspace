"""The capabilities a model adapter declares and the Model fields they allow (handoff Component_Editors.md §1 Model).

A `provider` descriptor declares `capabilities`: the model identifiers it serves (the first is its default), its
input and output modalities, whether it gives structured output and supports tool calls, its output and time limits
(maxima) and whether it takes a connection reference (`none`, `optional` or `required`). A Model body pins, beside
its `provider` and `settings`, the `model` identifier, `modalities`, `structuredOutput`, `toolSupport`, `limits`
{outputTokens, timeMs} and `connection`; each is optional and resolves to what the adapter declares (`spec`). An
option the adapter does not declare is refused at its field (`problems`), the same way as an undeclared setting.

A descriptor installed by an older build declares `capabilities` as a list of tags (`structured`, `text`, `tools`);
`declared` reads it as no model identifier, text modalities, the tool support of its implementation and no limit of
its own.
"""

from __future__ import annotations

import re
from typing import Any, Callable

MODALITIES = ("text", "image", "audio", "file")
SIDES = ("input", "output")
CONNECTION_USE = ("none", "optional", "required")
LIMITS = {"outputTokens": 1_000_000, "timeMs": 3_600_000}  # the ceilings of any adapter's declared limits
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@-]{0,127}")
CONNECTION_NAME = re.compile(r"[a-z][a-z0-9._-]{0,63}")
# the connection references this host authorizes: none on the local profile (it has no network grant)
HOST_CONNECTIONS: frozenset[str] = frozenset()
FIELDS = ("model", "modalities", "structuredOutput", "toolSupport", "limits", "connection")


def descriptor_problems(d: dict[str, Any]) -> list[str]:
    """What is wrong with the `capabilities` a provider descriptor declares (every field is required)."""
    ref, c = d.get("ref"), d.get("capabilities")
    if not isinstance(c, dict):
        return [f"{ref}.capabilities: declare models, modalities, structuredOutput, toolSupport, limits and connection"]
    out = []
    ms = c.get("models")
    if not (isinstance(ms, list) and ms and all(isinstance(m, str) and MODEL_ID.fullmatch(m) for m in ms)
            and len(set(ms)) == len(ms)):
        out.append(f"{ref}.capabilities.models: one or more distinct model identifiers (the first is the default)")
    mo = c.get("modalities")
    if not (isinstance(mo, dict) and set(mo) == set(SIDES) and all(
            isinstance(mo[s], list) and mo[s] and set(mo[s]) <= set(MODALITIES) for s in SIDES)):
        out.append(f"{ref}.capabilities.modalities: input and output, each some of {', '.join(MODALITIES)}")
    for k in ("structuredOutput", "toolSupport"):
        if not isinstance(c.get(k), bool):
            out.append(f"{ref}.capabilities.{k}: true or false")
    lim = c.get("limits")
    if not (isinstance(lim, dict) and set(lim) == set(LIMITS)
            and all(type(lim[k]) is int and 0 < lim[k] <= LIMITS[k] for k in LIMITS)):
        out.append(f"{ref}.capabilities.limits: outputTokens (1..{LIMITS['outputTokens']}) and timeMs "
                   f"(1..{LIMITS['timeMs']})")
    if c.get("connection") not in CONNECTION_USE:
        out.append(f"{ref}.capabilities.connection: one of {', '.join(CONNECTION_USE)}")
    extra = sorted(set(c) - {"models", "modalities", "structuredOutput", "toolSupport", "limits", "connection"})
    if extra:
        out.append(f"{ref}.capabilities: unknown {', '.join(extra)}")
    return out


def declared(pd: dict[str, Any] | None) -> dict[str, Any]:
    """The capabilities a provider descriptor declares, in one shape (`legacy`: an older build's list of tags)."""
    c = (pd or {}).get("capabilities")
    if isinstance(c, dict):
        return {"models": list(c.get("models") or []),
                "modalities": {s: list((c.get("modalities") or {}).get(s) or []) for s in SIDES},
                "structuredOutput": bool(c.get("structuredOutput")), "toolSupport": bool(c.get("toolSupport")),
                "limits": dict(c.get("limits") or {}), "connection": c.get("connection") or "none", "legacy": False}
    from . import impls  # an older list named no tool support of its own: the implementation's is read

    impls.load()
    tags = [t for t in (c or []) if isinstance(t, str)]
    uses = bool(getattr(impls.PROVIDERS.get((pd or {}).get("impl") or ""), "uses_tools", False))
    return {"models": [], "modalities": {"input": ["text"], "output": ["text"] if "text" in tags else []},
            "structuredOutput": "structured" in tags, "toolSupport": "tools" in tags or uses, "limits": {},
            "connection": "none", "legacy": True}


def tags(c: dict[str, Any]) -> list[str]:
    """The capability tags of a declared or resolved block, as an Agent's `needs` names them."""
    return ((["structured"] if c.get("structuredOutput") else [])
            + [m for m in MODALITIES if m in ((c.get("modalities") or {}).get("output") or [])]
            + (["tools"] if c.get("toolSupport") else []))


def spec(pd: dict[str, Any] | None, body: dict[str, Any]) -> dict[str, Any]:
    """What a Model revision pins, each field it omits resolved to what its adapter declares: the model identifier
    (the adapter's default), the modalities, structured output, tool support, the limits and the connection."""
    d = declared(pd)
    mo = body.get("modalities") if isinstance(body.get("modalities"), dict) else {}
    lim = body.get("limits") if isinstance(body.get("limits"), dict) else {}
    return {"model": body["model"] if isinstance(body.get("model"), str) else (d["models"] or [None])[0],
            "modalities": {s: list(mo[s]) if isinstance(mo.get(s), list) else list(d["modalities"][s]) for s in SIDES},
            "structuredOutput": body["structuredOutput"] if isinstance(body.get("structuredOutput"), bool)
            else d["structuredOutput"],
            "toolSupport": body["toolSupport"] if isinstance(body.get("toolSupport"), bool) else d["toolSupport"],
            "limits": {k: lim[k] if type(lim.get(k)) is int else d["limits"].get(k) for k in LIMITS},
            "connection": body.get("connection") if isinstance(body.get("connection"), str) else None}


def problems(pd: dict[str, Any], body: dict[str, Any], diag: Callable[..., dict[str, Any]],
             connections: frozenset[str] | None = None) -> list[dict[str, Any]]:
    """Every field of a Model body its adapter does not allow, at that field (`diag(path, code, message[, repair])`)."""
    d, ref = declared(pd), pd.get("ref")
    hosts = HOST_CONNECTIONS if connections is None else connections
    out = []
    if "model" in body and body["model"] is not None:
        m = body["model"]
        if not (isinstance(m, str) and MODEL_ID.fullmatch(m)):
            out.append(diag("model", "invalid_model", "the model identifier is a name the adapter serves"))
        elif m not in d["models"]:
            out.append(diag("model", "unsupported_model", f"{ref} serves {', '.join(d['models']) or 'no named model'}",
                            "pick a model identifier the adapter declares"))
    if "modalities" in body:
        mo = body["modalities"]
        if not isinstance(mo, dict) or not set(mo) <= set(SIDES):
            out.append(diag("modalities", "invalid_modalities", "modalities has input and output lists"))
        else:
            for s in SIDES:
                if s not in mo:
                    continue
                v = mo[s]
                if not (isinstance(v, list) and v and all(isinstance(x, str) for x in v)):
                    out.append(diag(f"modalities.{s}", "invalid_modalities", f"{s} lists one or more modalities"))
                elif set(v) - set(d["modalities"][s]):
                    out.append(diag(f"modalities.{s}", "unsupported_modality",
                                    f"{ref} {s}s {', '.join(d['modalities'][s]) or 'nothing'}, not "
                                    f"{', '.join(sorted(set(v) - set(d['modalities'][s])))}"))
    for k, what in (("structuredOutput", "structured output"), ("toolSupport", "tool calls")):
        if k not in body:
            continue
        if not isinstance(body[k], bool):
            out.append(diag(k, "invalid_option", f"{k} is true or false"))
        elif body[k] and not d[k]:
            out.append(diag(k, "unsupported_option", f"{ref} declares no {what}", f"set {k} to false"))
    if "limits" in body:
        lim = body["limits"]
        if not isinstance(lim, dict):
            out.append(diag("limits", "invalid_limit", "limits has outputTokens and timeMs"))
        else:
            for k, v in lim.items():
                cap = d["limits"].get(k, LIMITS.get(k))
                if k not in LIMITS:
                    out.append(diag(f"limits.{k}", "unsupported_option", f"{ref} has no limit {k}"))
                elif not (type(v) is int and v > 0):
                    out.append(diag(f"limits.{k}", "invalid_limit", f"{k} is a positive whole number"))
                elif v > cap:
                    out.append(diag(f"limits.{k}", "limit_exceeded", f"{ref} allows at most {cap} ({k})",
                                    f"set {k} to {cap} or less"))
    c = body.get("connection")
    if c is not None:
        if not (isinstance(c, str) and CONNECTION_NAME.fullmatch(c)):
            out.append(diag("connection", "invalid_connection", "a connection reference is a name, never a secret"))
        elif d["connection"] == "none":
            out.append(diag("connection", "unsupported_connection", f"{ref} takes no connection reference",
                            "clear the connection"))
        elif c not in hosts:
            out.append(diag("connection", "unauthorized_connection",
                            f"this host authorizes no connection {c}", "pick a connection this host authorizes"))
    elif d["connection"] == "required":
        out.append(diag("connection", "missing_connection", f"{ref} requires a connection reference"))
    return out


def output_tokens(inst: Any, request: dict[str, Any], values: Any) -> int:
    """The output tokens of one answer: what the provider reports, else the deterministic estimate (one token per
    four bytes of canonical JSON)."""
    from .impls.core import tokens

    if hasattr(inst, "usage"):
        try:
            for u in inst.usage(request, {"data": values}) or []:
                if u.get("metric") == "output_tokens" and type(u.get("value")) is int:
                    return u["value"]
        except Exception:  # noqa: BLE001 (a provider whose usage fails is estimated)
            pass
    return tokens(values)


def observed_identity(inst: Any, requested: str | None) -> str | None:
    """The model identity the implementation answers as: the requested one when it serves it, else its first (or
    None when it names none)."""
    served = [m for m in getattr(inst, "models", ()) if isinstance(m, str)]
    if requested in served:
        return requested
    return served[0] if served else None


def options() -> dict[str, list[str]]:
    """What a Model editor may offer beside an adapter's declaration: the modality vocabulary and the connection
    references this host authorizes."""
    return {"modalities": list(MODALITIES), "connections": sorted(HOST_CONNECTIONS)}
