from __future__ import annotations

from conftest import PAGE, auth, owner_client, publish


def test_publish_owner_preview_flow(admin, viewer):
    art = publish(admin, "Home server snapshot", slug="server-snapshot")
    assert art["slug"] == "server-snapshot"
    assert art["version"] == 1
    assert art["url"] == "http://testserver/a/server-snapshot/"

    # No session: the owner URL redirects to Hermes login; the API is a JSON 401
    r = viewer.get("/a/server-snapshot/", follow_redirects=False)
    assert r.status_code == 302
    loc = r.headers["location"]
    assert loc.startswith("http://testserver/login?next=")
    assert "owner-bridge" in loc and "server-snapshot" in loc
    r = viewer.get("/a/server-snapshot/api/me")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "unauthorized"

    v = owner_client(admin, viewer, "server-snapshot")
    page = v.get("/a/server-snapshot/")
    assert page.status_code == 200
    assert '<script src="/sdk/artifacts.js" data-slug="server-snapshot"></script>' in page.text
    assert page.text.index("artifacts.js") < page.text.index("</head>")
    assert "Hello" in page.text

    me = v.get("/a/server-snapshot/api/me")
    assert me.status_code == 200
    assert me.json() == {"slug": "server-snapshot", "version": 1}


def test_owner_data_crud(admin, viewer):
    art = publish(admin, "Data page", slug="data-page")
    v = owner_client(admin, viewer, "data-page")
    base = "/a/data-page/api"

    r = v.put(f"{base}/db/notes/n1", json={"text": "hello", "status": "open", "priority": 2})
    assert r.status_code == 200, r.text
    first = r.json()
    assert first["id"] == "n1" and first["rev"] == 1 and "updated_at" in first

    got = v.get(f"{base}/db/notes/n1").json()
    assert got["body"] == {"text": "hello", "status": "open", "priority": 2}
    assert got["rev"] == 1

    # find / count
    found = v.post(f"{base}/db/notes:find", json={"filter": {"status": "open"}}).json()
    assert [d["id"] for d in found["items"]] == ["n1"]
    assert v.post(f"{base}/db/notes:count", json={"filter": {"priority": {"$gte": 2}}}).json() == {"count": 1}

    # rejected operator never reaches the engine
    bad = v.post(f"{base}/db/notes:find", json={"filter": {"$where": "1"}})
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "invalid"

    # patch -> rev bumps, fields merge
    patched = v.patch(f"{base}/db/notes/n1", json={"status": "done"}).json()
    assert patched["rev"] == 2
    got = v.get(f"{base}/db/notes/n1").json()
    assert got["body"]["status"] == "done" and got["body"]["text"] == "hello"

    # If-Match mismatch -> 409 conflict with current rev
    conflict = v.put(f"{base}/db/notes/n1", json={"text": "x"}, headers={"If-Match": "1"})
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "conflict"
    assert conflict.json()["error"]["current_rev"] == 2

    # correct rev works
    ok = v.put(f"{base}/db/notes/n1", json={"text": "x"}, headers={"If-Match": "2"})
    assert ok.status_code == 200 and ok.json()["rev"] == 3

    # list with prefix + cursor
    for i in range(3):
        assert v.put(f"{base}/db/notes/p{i}", json={"n": i}).status_code == 200
    page1 = v.get(f"{base}/db/notes", params={"prefix": "p", "limit": 2}).json()
    assert [d["id"] for d in page1["items"]] == ["p0", "p1"]
    assert page1["next"] == "p1"
    page2 = v.get(f"{base}/db/notes", params={"prefix": "p", "limit": 2, "cursor": page1["next"]}).json()
    assert [d["id"] for d in page2["items"]] == ["p2"]

    # owner's own per-visitor store works in the page without extra params
    r = v.put(f"{base}/my/prefs/p1", json={"theme": "dark"})
    assert r.status_code == 200, r.text
    assert v.get(f"{base}/my/prefs/p1").json()["body"] == {"theme": "dark"}

    # delete
    assert v.delete(f"{base}/db/notes/n1").status_code == 200
    missing = v.get(f"{base}/db/notes/n1")
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "not_found"

    # audit trail: owner data.write rows exist, no bodies in detail
    events = admin.get("/admin/v1/events", params={"artifact_id": art["id"], "kind": "data.write"}, headers=auth()).json()
    assert events["items"]
    for e in events["items"]:
        assert "text" not in (e["detail"] or {})


def test_unpublished_hides_page(admin, viewer):
    publish(admin, "Hidden", slug="hidden")
    v = owner_client(admin, viewer, "hidden")
    r = admin.patch("/admin/v1/artifacts/hidden", json={"status": "unpublished"}, headers=auth())
    assert r.status_code == 200 and r.json()["status"] == "unpublished"
    page = v.get("/a/hidden/")
    assert page.status_code == 404
    # republishing via a new version makes it visible again
    import base64

    admin.post(
        "/admin/v1/artifacts/hidden/versions",
        json={"html": base64.b64encode(b"<html><head></head><body>v2</body></html>").decode()},
        headers=auth(),
    )
    assert v.get("/a/hidden/").status_code == 200
