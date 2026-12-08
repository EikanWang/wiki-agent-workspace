"""The UI layout kept per account on the server (/ui-state): merge, delete, validation, one layout per login identity."""

from __future__ import annotations

import httpx

from backend.app.models import LoginSession

from conftest import ORIGIN, Api


async def test_ui_state_merges_and_deletes_and_survives_a_restart(running_app):
    h = await running_app()
    assert (await h.api.get("/api/v1/ui-state")).json() == {"state": {}}
    r = await h.api.put("/api/v1/ui-state", json={"state": {"waw.pane.pr.side": '{"size":300,"folded":true}', "waw.prefs": '{"panelOpen":false}'}})
    assert r.status_code == 200, r.text
    r = await h.api.put("/api/v1/ui-state", json={"state": {"waw.keep.pr.mainFolded": '{"v":false,"t":1}', "waw.prefs": None,
                                                            "waw.mon.list": "0"}})
    assert r.json()["state"] == {"waw.pane.pr.side": '{"size":300,"folded":true}', "waw.keep.pr.mainFolded": '{"v":false,"t":1}', "waw.mon.list": "0"}
    await h.stop()
    h2 = await running_app()
    assert (await h2.api.get("/api/v1/ui-state")).json()["state"]["waw.pane.pr.side"] == '{"size":300,"folded":true}'
    assert (await h2.api.delete("/api/v1/ui-state")).status_code == 200
    assert (await h2.api.get("/api/v1/ui-state")).json() == {"state": {}}


async def test_ui_state_is_per_account(running_app):
    h = await running_app()
    with h.ctx.db.write() as s:
        for row in s.query(LoginSession).all():
            row.identity = "github:EikanWang"
    await h.api.put("/api/v1/ui-state", json={"state": {"waw.prefs": '{"sidebarOpen":false}'}})
    other = Api(httpx.AsyncClient(transport=httpx.ASGITransport(app=h.app), base_url=ORIGIN))
    try:
        assert (await other.login()).status_code == 200  # the access token: another account
        assert (await other.get("/api/v1/ui-state")).json() == {"state": {}}
        await other.put("/api/v1/ui-state", json={"state": {"waw.prefs": '{"sidebarOpen":true}'}})
        assert (await h.api.get("/api/v1/ui-state")).json()["state"] == {"waw.prefs": '{"sidebarOpen":false}'}
        assert (await other.get("/api/v1/ui-state")).json()["state"] == {"waw.prefs": '{"sidebarOpen":true}'}
    finally:
        await other.c.aclose()
    from backend.app.kv import kv_get

    assert kv_get(h.ctx, "ui_state:github:eikanwang", None) == {"waw.prefs": '{"sidebarOpen":false}'}
    assert kv_get(h.ctx, "ui_state:token", None) == {"waw.prefs": '{"sidebarOpen":true}'}


async def test_ui_state_validation_and_auth(running_app):
    h = await running_app()
    for bad in ({"waw.docTabs.x": "[]"}, {"waw.keep.": "1"}, {"secret": "x"}, {"waw.pane.a b": "1"}):
        r = await h.api.put("/api/v1/ui-state", json={"state": bad})
        assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_UI_STATE_KEY", r.text
    r = await h.api.put("/api/v1/ui-state", json={"state": [1]})
    assert r.status_code == 400
    r = await h.api.put("/api/v1/ui-state", json={"state": {f"waw.pane.p{i}": "{}" for i in range(501)}})
    assert r.status_code == 400 and r.json()["error"]["code"] == "UI_STATE_TOO_LARGE"
    r = await h.api.put("/api/v1/ui-state", json={"state": {"waw.pane.big": "x" * 300_000}})
    assert r.status_code == 413 and r.json()["error"]["code"] == "UI_STATE_TOO_LARGE"
    assert (await h.api.get("/api/v1/ui-state")).json() == {"state": {}}  # nothing of a refused write is kept
    # a write needs the session's CSRF token and a same-origin Origin, like every other change
    r = await h.api.c.put("/api/v1/ui-state", json={"state": {"waw.prefs": "{}"}}, headers={"origin": ORIGIN})
    assert r.status_code == 403
    r = await h.api.c.put("/api/v1/ui-state", json={"state": {"waw.prefs": "{}"}}, headers={"x-csrf-token": h.api.csrf or ""})
    assert r.status_code == 403
    r = await h.api.c.put("/api/v1/ui-state", json={"state": {"waw.prefs": "{}"}}, headers={"origin": "http://evil.example", "x-csrf-token": h.api.csrf or ""})
    assert r.status_code == 403
    anon = httpx.AsyncClient(transport=httpx.ASGITransport(app=h.app), base_url=ORIGIN)
    try:
        assert (await anon.get("/api/v1/ui-state")).status_code == 401
        assert (await anon.put("/api/v1/ui-state", json={"state": {}}, headers={"origin": ORIGIN})).status_code == 401
    finally:
        await anon.aclose()
