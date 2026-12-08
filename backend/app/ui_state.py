"""The UI's layout remembered per account (login identity): which panels are folded, their sizes, the layout
preferences. The browser keeps a copy in localStorage (one per origin); this one follows the account across
browsers, host names and server restarts. kv ``ui_state:<identity>``: localStorage key -> value.
"""

from __future__ import annotations

import json
import re
import threading
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from .deps import AppContext, require_auth, require_auth_mutating
from .errors import ApiError, bad_request
from .kv import kv_get, kv_put

router = APIRouter()

MAX_KEYS = 500
MAX_BYTES = 256 * 1024
_PREFIXED = re.compile(r"^waw\.(?:pane|keep)\.[\w.#:/@-]{1,200}$")
_EXACT = frozenset({
    "waw.prefs", "waw.mon.list", "waw.insights.folded", "waw.insights.years", "waw.dev.myprs.open", "waw.dev.myprs.folded",
    "waw.reviews.collapsed", "waw.monitors.open",
})
_lock = threading.Lock()  # a read-merge-write at a time (a debounced write and the one sent as the page closes)


def _key(ctx: AppContext) -> str:
    return f"ui_state:{(ctx.identity or 'token').lower()}"  # a gateway login (no identity) is the token's


def load(ctx: AppContext) -> dict[str, Any]:
    v = kv_get(ctx, _key(ctx), {})
    return v if isinstance(v, dict) else {}


class UiStatePatch(BaseModel):
    state: dict[str, Any]


@router.get("/ui-state")
def get_ui_state(ctx: AppContext = Depends(require_auth)):
    return {"state": load(ctx)}


@router.put("/ui-state")
def put_ui_state(body: UiStatePatch, ctx: AppContext = Depends(require_auth_mutating)):
    """Merge the given keys into the account's layout; a key set to null is removed."""
    bad = [k for k in body.state if k not in _EXACT and not _PREFIXED.match(k)]
    if bad:
        raise bad_request(f"not a layout key: {bad[0][:80]!r}", "INVALID_UI_STATE_KEY")
    with _lock:
        state = load(ctx)
        for k, v in body.state.items():
            if v is None:
                state.pop(k, None)
            else:
                state[k] = v
        if len(state) > MAX_KEYS:
            raise bad_request(f"too many layout keys (at most {MAX_KEYS})", "UI_STATE_TOO_LARGE")
        if len(json.dumps(state)) > MAX_BYTES:
            raise ApiError(413, "UI_STATE_TOO_LARGE", f"the layout is larger than {MAX_BYTES // 1024} KB")
        kv_put(ctx, _key(ctx), state)
    return {"state": state}


@router.delete("/ui-state")
def delete_ui_state(ctx: AppContext = Depends(require_auth_mutating)):
    """Forget the account's layout (the next page load keeps the browser's own)."""
    with _lock:
        kv_put(ctx, _key(ctx), {})
    return {"state": {}}
