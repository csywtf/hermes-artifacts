from __future__ import annotations

import importlib.util
import json
import sys
import types
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from conftest import PAGE, auth

ROOT = Path(__file__).resolve().parents[1]


def _load_plugin_package():
    if "hap" in sys.modules:
        return sys.modules["hap.tools"], sys.modules["hap.lib.client"]
    pkg = types.ModuleType("hap")
    pkg.__path__ = [str(ROOT)]
    sys.modules["hap"] = pkg
    lib = types.ModuleType("hap.lib")
    lib.__path__ = [str(ROOT / "lib")]
    sys.modules["hap.lib"] = lib
    spec = importlib.util.spec_from_file_location("hap.lib.client", ROOT / "lib" / "client.py")
    client_mod = importlib.util.module_from_spec(spec)
    sys.modules["hap.lib.client"] = client_mod
    spec.loader.exec_module(client_mod)
    spec = importlib.util.spec_from_file_location("hap.tools", ROOT / "tools.py")
    tools = importlib.util.module_from_spec(spec)
    sys.modules["hap.tools"] = tools
    spec.loader.exec_module(tools)
    return tools, client_mod


def _load_plugin_api():
    name = "hap_dashboard_plugin_api"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "dashboard" / "plugin_api.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class AdminAdapter:
    """Routes a plugin client call into the admin TestClient."""

    def __init__(self, admin, make_error):
        self.admin = admin
        self.make_error = make_error

    def request(self, method, path, body=None, params=None, headers=None):
        hdrs = {**auth(), **(headers or {})}
        r = self.admin.request(method, path, json=body if body is not None else None, params=params, headers=hdrs)
        if r.status_code >= 400:
            try:
                err = r.json().get("error", {})
            except Exception:
                err = {}
            if not err:
                err = {"message": r.text, "code": "error"}
            raise self.make_error(err, r.status_code)
        return r.json() if r.content else None

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, body=None, **kw):
        return self.request("POST", path, body=body, **kw)

    def put(self, path, body=None, **kw):
        return self.request("PUT", path, body=body, **kw)

    def patch(self, path, body=None, **kw):
        return self.request("PATCH", path, body=body, **kw)

    def delete(self, path, **kw):
        return self.request("DELETE", path, **kw)


@pytest.fixture
def tools_mod(admin, monkeypatch):
    tools, client_mod = _load_plugin_package()
    adapter = AdminAdapter(admin, lambda err, st: client_mod.ArtifactsError(err.get("message", ""), err.get("code", "error"), st))
    monkeypatch.setattr(tools, "_client", lambda: adapter)
    return tools


def test_tools_registered_with_names(tools_mod, monkeypatch):
    monkeypatch.setenv("ARTIFACTS_ADMIN_TOKEN", "x")
    calls = []

    class Ctx:
        def register_tool(self, **kw):
            calls.append(kw)

    tools_mod.register_tools(Ctx())
    names = [c["name"] for c in calls]
    assert names == [
        "artifact_publish", "artifact_update", "artifact_list", "artifact_delete",
        "artifact_share", "artifact_revoke_share", "artifact_data",
    ]
    assert all(c["toolset"] == "artifacts" and c["check_fn"]() for c in calls)


def test_parse_duration(tools_mod):
    assert tools_mod.parse_duration(None) is None
    assert tools_mod.parse_duration("7d") == 604800
    assert tools_mod.parse_duration("24h") == 86400
    assert tools_mod.parse_duration("30m") == 1800
    assert tools_mod.parse_duration(120) == 120
    with pytest.raises(tools_mod.ArtifactsError):
        tools_mod.parse_duration("soon")


def test_publish_list_update_share_delete(tools_mod, tmp_path, admin):
    f = tmp_path / "page.html"
    f.write_text("<html><head><title>Tool Page</title></head><body>hi</body></html>")
    pub = json.loads(tools_mod.handle_publish({"path": str(f), "slug": "tool-page"}))
    assert pub["slug"] == "tool-page" and pub["visibility"] == "owner-only"
    assert pub["title"] == "Tool Page"

    listed = json.loads(tools_mod.handle_list({}))
    assert listed["count"] == 1 and listed["items"][0]["slug"] == "tool-page"

    # metadata-only update
    upd = json.loads(tools_mod.handle_update({"id": "tool-page", "title": "Renamed"}))
    assert upd["metadata_updated"] == ["title"] and "published_new_version" not in upd

    # new version + metadata together
    f.write_text("<html><head><title>Tool Page</title></head><body>v2</body></html>")
    upd = json.loads(tools_mod.handle_update({"id": "tool-page", "path": str(f), "description": "d"}))
    assert upd["published_new_version"] is True and upd["version"] == 2
    assert upd["metadata_updated"] == ["description"]

    # share defaults to no expiry; label passes through
    share = json.loads(tools_mod.handle_share({"id": "tool-page", "label": "x"}))
    assert share["expires_at"] is None and "/s/" in share["share_url"]
    timed = json.loads(tools_mod.handle_share({"id": "tool-page", "expires_in": "7d"}))
    assert timed["expires_at"] is not None
    assert json.loads(tools_mod.handle_revoke_share({"share_id": share["share_id"]}))["revoked_at"] is not None

    # data ops
    put = json.loads(tools_mod.handle_data({"id": "tool-page", "op": "put", "collection": "notes", "doc": "n1", "body": {"a": 1}}))
    assert put["rev"] == 1
    got = json.loads(tools_mod.handle_data({"id": "tool-page", "op": "get", "collection": "notes", "doc": "n1"}))
    assert got["body"] == {"a": 1}
    assert "common" in json.loads(tools_mod.handle_data({"id": "tool-page", "op": "list_collections"}))["collections"]

    deleted = json.loads(tools_mod.handle_delete({"id": "tool-page"}))
    assert deleted["deleted"] is True


def test_errors_are_reported(tools_mod, tmp_path):
    err = json.loads(tools_mod.handle_publish({"path": str(tmp_path / "missing.html")}))
    assert err["code"] == "invalid"
    err = json.loads(tools_mod.handle_publish({"path": str(tmp_path / "nope.html")}))
    assert "error" in err
    err = json.loads(tools_mod.handle_update({"id": "x"}))
    assert err["code"] == "invalid"


def test_dashboard_proxy(admin, tmp_path):
    mod = _load_plugin_api()
    adapter = AdminAdapter(admin, lambda err, st: mod.ProxyHTTPError(err.get("code", "error"), err.get("message", ""), st))
    mod._call = adapter.request

    app = FastAPI()
    app.include_router(mod.router, prefix="/api/plugins/hermes-artifacts")
    c = TestClient(app)

    cfg = c.get("/api/plugins/hermes-artifacts/config").json()
    assert "base_url" in cfg and "configured" in cfg

    f = tmp_path / "p.html"
    f.write_text(PAGE)
    r = c.post("/api/plugins/hermes-artifacts/artifacts", json={"title": "Via Proxy", "slug": "via-proxy", "path": str(f)})
    assert r.status_code == 200, r.text
    art = r.json()
    aid = art["id"]

    assert c.get("/api/plugins/hermes-artifacts/artifacts").json()["items"][0]["slug"] == "via-proxy"
    assert c.get(f"/api/plugins/hermes-artifacts/artifacts/{aid}").json()["current_version"] == 1
    tok = c.post(f"/api/plugins/hermes-artifacts/artifacts/{aid}/preview-token").json()
    assert "/o/" in tok["url"]

    # owner sign-in bridge (the web server's /login?next= returns here after auth)
    br = c.get("/api/plugins/hermes-artifacts/owner-bridge?slug=via-proxy", follow_redirects=False)
    assert br.status_code == 302 and "/o/" in br.headers["location"]

    # share
    sh = c.post(f"/api/plugins/hermes-artifacts/artifacts/{aid}/shares", json={"label": "desk"})
    assert sh.status_code == 200 and sh.json()["expires_at"] is None
    shares = c.get(f"/api/plugins/hermes-artifacts/artifacts/{aid}/shares").json()["items"]
    assert len(shares) == 1
    assert c.delete(f"/api/plugins/hermes-artifacts/shares/{sh.json()['id']}").status_code == 200

    # data
    put = c.put(f"/api/plugins/hermes-artifacts/artifacts/{aid}/db/common/notes/n1", json={"status": "open"})
    assert put.status_code == 200, put.text
    found = c.post(
        f"/api/plugins/hermes-artifacts/artifacts/{aid}/db/common/notes:find",
        json={"filter": {"status": "open"}},
    ).json()
    assert found["items"][0]["id"] == "n1"
    assert c.get(f"/api/plugins/hermes-artifacts/artifacts/{aid}/db").json()["docs"] == 1
    assert c.post(
        f"/api/plugins/hermes-artifacts/artifacts/{aid}/db:reset", json={"scope": "common", "collection": "notes"}
    ).json()["docs_deleted"] == 1

    # events + errors pass through with real status codes
    assert c.get("/api/plugins/hermes-artifacts/events").json()["items"]
    bad = c.get("/api/plugins/hermes-artifacts/artifacts/nope")
    assert bad.status_code == 404 and bad.json()["error"]["code"] == "not_found"
    bad = c.post(f"/api/plugins/hermes-artifacts/artifacts/{aid}/versions", json={})
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "invalid"

    # delete
    assert c.delete(f"/api/plugins/hermes-artifacts/artifacts/{aid}").status_code == 200
