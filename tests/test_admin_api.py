from __future__ import annotations

import base64

from conftest import PAGE, auth, b64, publish


def test_admin_requires_bearer(admin):
    assert admin.get("/admin/v1/artifacts").status_code == 401
    assert admin.get("/admin/v1/artifacts", headers={"Authorization": "Bearer wrong"}).status_code == 401
    body = admin.get("/admin/v1/artifacts").json()
    assert body["error"]["code"] == "unauthorized"


def test_artifact_lifecycle(admin, viewer):
    art = publish(admin, "My Page", slug="my-page")
    aid = art["id"]

    # list + get
    items = admin.get("/admin/v1/artifacts", headers=auth()).json()["items"]
    assert len(items) == 1 and items[0]["slug"] == "my-page"
    full = admin.get(f"/admin/v1/artifacts/{aid}", headers=auth()).json()
    assert full["current_version"] == 1 and len(full["versions"]) == 1 and full["usage"]["versions"] == 1

    # patch metadata
    r = admin.patch(f"/admin/v1/artifacts/{aid}", json={"title": "Renamed", "description": "d"}, headers=auth())
    assert r.status_code == 200 and r.json()["title"] == "Renamed"
    # slug conflict -> 409
    publish(admin, "Other", slug="other")
    r = admin.patch(f"/admin/v1/artifacts/{aid}", json={"slug": "other"}, headers=auth())
    assert r.status_code == 409 and r.json()["error"]["code"] == "conflict"

    # new version moves current_version; slug URL serves the newest HTML
    v2 = "<html><head></head><body>VERSION TWO</body></html>"
    r = admin.post(f"/admin/v1/artifacts/{aid}/versions", json={"html": b64(v2), "note": "second"}, headers=auth())
    assert r.status_code == 200 and r.json()["version"] == 2
    assert r.json()["url"] == "http://testserver/a/my-page/"
    tok = admin.post(f"/admin/v1/artifacts/{aid}/preview-token", headers=auth()).json()["url"]
    assert "/a/my-page/?owner=" in tok
    from conftest import owner_client

    v = owner_client(admin, viewer, aid)
    assert "VERSION TWO" in v.get("/a/my-page/").text
    full = admin.get(f"/admin/v1/artifacts/{aid}", headers=auth()).json()
    assert full["current_version"] == 2 and len(full["versions"]) == 2

    # publish with bad base64 -> 400
    r = admin.post(f"/admin/v1/artifacts/{aid}/versions", json={"html": "not base64!!"}, headers=auth())
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid"

    # duplicate explicit slug -> conflict; auto suffix for derived slug
    r = admin.post("/admin/v1/artifacts", json={"title": "Other", "html": b64(PAGE)}, headers=auth())
    assert r.status_code == 201 and r.json()["slug"] == "other-2"
    r = admin.post("/admin/v1/artifacts", json={"title": "Dup", "slug": "other", "html": b64(PAGE)}, headers=auth())
    assert r.status_code == 409

    # audit rows for artifact ops
    ev = admin.get(f"/admin/v1/artifacts/{aid}/events", headers=auth()).json()["items"]
    kinds = [e["kind"] for e in ev]
    assert "artifact.create" in kinds and "artifact.publish_version" in kinds and "artifact.update" in kinds

    # delete (hard) with doc counts
    v.put(f"/a/my-page/api/db/notes/x", json={"a": 1})
    r = admin.delete(f"/admin/v1/artifacts/{aid}", headers=auth())
    assert r.status_code == 200 and r.json()["deleted"] is True
    assert r.json()["versions_deleted"] == 2 and r.json()["docs_deleted"] == 1
    assert admin.get(f"/admin/v1/artifacts/{aid}", headers=auth()).status_code == 404
    assert viewer.get("/a/my-page/").status_code == 404


def test_admin_find_and_validation(admin):
    art = publish(admin, "Query", slug="query")
    aid = art["id"]
    r = admin.put(f"/admin/v1/artifacts/{aid}/db/common/notes/n1", json={"status": "open", "n": 1}, headers=auth())
    assert r.status_code == 200, r.text
    r = admin.post(
        f"/admin/v1/artifacts/{aid}/db/common/notes:find",
        json={"filter": {"status": "open"}, "sort": [{"n": 1}], "limit": 10},
        headers=auth(),
    )
    assert r.status_code == 200 and r.json()["items"][0]["id"] == "n1"
    bad = admin.post(
        f"/admin/v1/artifacts/{aid}/db/common/notes:find",
        json={"filter": {"n": {"$regex": "1"}}},
        headers=auth(),
    )
    assert bad.status_code == 400
    bad_scope = admin.get(f"/admin/v1/artifacts/{aid}/db/bogus/notes", headers=auth())
    assert bad_scope.status_code == 400


def test_events_filters_and_pagination(admin):
    art = publish(admin, "Events", slug="events")
    for i in range(5):
        admin.put(f"/admin/v1/artifacts/{art['id']}/db/common/notes/n{i}", json={"i": i}, headers=auth())
    p1 = admin.get("/admin/v1/events", params={"limit": 3}, headers=auth()).json()
    assert len(p1["items"]) == 3 and p1["next"]
    p2 = admin.get("/admin/v1/events", params={"limit": 3, "cursor": p1["next"]}, headers=auth()).json()
    ids1 = {e["id"] for e in p1["items"]}
    ids2 = {e["id"] for e in p2["items"]}
    assert ids1.isdisjoint(ids2)
    only_writes = admin.get("/admin/v1/events", params={"kind": "data.write", "artifact_id": art["id"]}, headers=auth()).json()["items"]
    assert len(only_writes) == 5 and all(e["actor"] == "owner" for e in only_writes)
    r = admin.delete("/admin/v1/events", headers=auth())
    assert r.status_code == 200 and r.json()["deleted"] >= 6
    assert admin.get("/admin/v1/events", headers=auth()).json()["items"] == []


def test_sdk_served(viewer):
    r = viewer.get("/sdk/artifacts.js")
    assert r.status_code == 200
    assert "javascript" in r.headers["content-type"]
    assert "window.artifacts" in r.text and "myDb" in r.text
