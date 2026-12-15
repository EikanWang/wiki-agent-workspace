"""Store administration through a running WAW server (`python -m backend.app.studio --server URL …`).

While a server is running it owns the engines of the stores it has opened, so resetting or changing a store from a
second process would leave the server on a deleted file. These commands go through the server's own routes
instead. The access token is read from the settings and never printed; the login is ended afterwards."""

import json
import urllib.error
import urllib.request
from http.cookiejar import CookieJar
from typing import Any
from urllib.parse import quote

from ..errors import ApiError


class Remote:
    def __init__(self, url: str, token: str):
        self.url = url.rstrip("/")
        self.token = token
        self.csrf = ""
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()),
                                                  urllib.request.ProxyHandler({}))

    def call(self, method: str, path: str, body: Any = None) -> Any:
        headers = {"Origin": self.url, "Content-Type": "application/json"}
        if self.csrf:
            headers["X-CSRF-Token"] = self.csrf
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.url + "/api/v1" + path, data=data, method=method, headers=headers)
        try:
            with self.opener.open(req, timeout=60) as resp:
                return json.loads(resp.read() or b"null")
        except urllib.error.HTTPError as exc:
            try:
                err = json.loads(exc.read()).get("error") or {}
            except ValueError:
                err = {}
            raise ApiError(exc.code, err.get("code") or "http_error",
                           f"{method} {path}: {err.get('message') or exc.reason}") from None

    def __enter__(self) -> "Remote":
        self.csrf = self.call("POST", "/auth/login", {"token": self.token})["csrf_token"]
        return self

    def __exit__(self, *exc: Any) -> None:
        try:
            self.call("POST", "/auth/logout", {})
        except (ApiError, OSError):
            pass


def run(url: str, token: str, command: str, name: str, args: Any) -> Any:
    s = "/studio/stores/" + quote(name, safe="")
    with Remote(url, token) as r:
        if command == "stores":
            return r.call("GET", "/studio/stores")
        if command == "status":
            return r.call("GET", s)
        if command == "init":
            return r.call("POST", s + "/init", {})
        if command == "reset":
            return r.call("POST", s + "/reset", {"confirm": name})
        if command == "packs":
            return r.call("GET", s + "/packs")
        if command == "install-pack":
            return r.call("POST", s + "/packs", {"packs": args.packs})
        if command == "projects":
            return r.call("GET", s + "/projects")
        if command == "sources":
            p = s + "/projects/" + quote(args.project, safe="") + "/sources"
            if not args.add:
                return r.call("GET", p)
            rows = json.loads(open(args.add, encoding="utf-8").read())
            return r.call("POST", p, rows if isinstance(rows, dict) else {"rows": rows})
    raise ValueError(f"{command} cannot be sent to a server")
