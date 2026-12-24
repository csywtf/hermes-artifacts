from __future__ import annotations

import sqlite3

from fastapi.testclient import TestClient

from conftest import auth, owner_client, publish, visitor_client


def create_share(admin, art, **kw):
    r = admin.post("/admin/v1/artifacts/{}/shares".format(art["id"]), json=kw, headers=auth())
    assert r.status_code == 201, r.text
    return r.json()


def test_share_defaults_and_redemption(admin, viewer):
    art = publish(admin, "Shared page", slug="shared")
    share = create_share(admin, art, label="for Bijou")
    assert share["expires_at"] is None  # default: no expiry
    assert share["url"].startswith("http://testserver/s/")

    a, personal_path = visitor_client(viewer, share["url"])
    assert personal_path.startswith("/s/")
    assert "artifacts.js" in a.get(personal_path).text  # stays on the personal URL, no redirect
    me = a.get("/a/shared/api/me").json()
    assert me["slug"] == "shared" and me["visitor_id"].startswith("vis_")

    listed = admin.get(f"/admin/v1/artifacts/{art['id']}/shares", headers=auth()).json()["items"]
    assert len(listed) == 1 and listed[0]["uses"] == 1
    assert "token" not in listed[0] and "token_hash" not in listed[0]

    page = a.get("/a/shared/")
    assert page.status_code == 200 and "artifacts.js" in page.text


def test_visitor_data_isolation(admin, viewer):
    art = publish(admin, "Isolated", slug="isolated")
    share = create_share(admin, art)
    a, _ = visitor_client(viewer, share["url"])
    b, _ = visitor_client(viewer, share["url"])
    me_a = a.get("/a/isolated/api/me").json()["visitor_id"]
    me_b = b.get("/a/isolated/api/me").json()["visitor_id"]
    assert me_a != me_b

    # per-visitor store: A writes, B cannot see it
    assert a.put("/a/isolated/api/my/notes/note1", json={"who": "a"}).status_code == 200
    assert b.get("/a/isolated/api/my/notes/note1").status_code == 404
    b.put("/a/isolated/api/my/notes/note1", json={"who": "b"})
    assert a.get("/a/isolated/api/my/notes/note1").json()["body"] == {"who": "a"}
    assert b.get("/a/isolated/api/my/notes/note1").json()["body"] == {"who": "b"}

    a_find = a.post("/a/isolated/api/my/notes:find", json={"filter": {}}).json()
    assert len(a_find["items"]) == 1 and a_find["items"][0]["body"]["who"] == "a"
    assert a.post("/a/isolated/api/my/notes:count", json={}).json() == {"count": 1}

    # common store: shared between visitors
    assert a.put("/a/isolated/api/db/notes/common1", json={"shared": True}).status_code == 200
    assert b.get("/a/isolated/api/db/notes/common1").json()["body"] == {"shared": True}

    # a visitor cannot forge _visitor via the body
    bad = a.put("/a/isolated/api/my/notes/forged", json={"_visitor": me_b, "x": 1})
    assert bad.status_code == 400

    # owner in the page gets a pseudo-visitor "owner"; ?visitor_id= inspects a real one
    owner = owner_client(admin, viewer, "isolated")
    assert owner.post("/a/isolated/api/my/notes:find", json={"filter": {}}).json()["items"] == []
    seen_a = owner.post(f"/a/isolated/api/my/notes:find?visitor_id={me_a}", json={"filter": {}}).json()["items"]
    assert len(seen_a) == 1 and seen_a[0]["body"]["who"] == "a"
    # admin API sees both visitors' docs when unfiltered
    all_docs = admin.post(
        f"/admin/v1/artifacts/{art['id']}/db/user/notes:find", json={"filter": {}}, headers=auth()
    ).json()["items"]
    assert sorted(d["body"]["who"] for d in all_docs) == ["a", "b"]

    # admin sees visitors with per-visitor doc counts
    visitors = admin.get(f"/admin/v1/artifacts/{art['id']}/visitors", headers=auth()).json()["items"]
    docs = {v["id"]: v["docs"] for v in visitors}
    assert docs[me_a] == 1 and docs[me_b] == 1
    assert all("secret_hash" not in v for v in visitors)

    # admin db overview lists both stores
    ov = admin.get(f"/admin/v1/artifacts/{art['id']}/db", headers=auth()).json()
    assert any(c["name"] == "notes" for c in ov["collections"]["common"])
    assert any(c["name"] == "notes" for c in ov["collections"]["user"])

    # owner writes to per-visitor data need visitor_id
    r = admin.put(f"/admin/v1/artifacts/{art['id']}/db/user/notes/admin1", json={"x": 1}, headers=auth())
    assert r.status_code == 400
    r = admin.put(
        f"/admin/v1/artifacts/{art['id']}/db/user/notes/admin1",
        params={"visitor_id": me_b},
        json={"x": 1},
        headers={**auth(), "Content-Type": "application/json"},
    )
    assert r.status_code == 200, r.text

    # reset one visitor's docs only
    rr = admin.post(
        f"/admin/v1/artifacts/{art['id']}/db:reset",
        json={"scope": "user", "visitor_id": me_a},
        headers=auth(),
    )
    assert rr.status_code == 200 and rr.json()["docs_deleted"] == 1
    assert a.get("/a/isolated/api/my/notes/note1").status_code == 404
    assert b.get("/a/isolated/api/my/notes/note1").status_code == 200


def test_revocation_and_expiry(admin, viewer, svc):
    art = publish(admin, "Revocable", slug="revocable")
    share = create_share(admin, art)
    a, _ = visitor_client(viewer, share["url"])
    assert a.get("/a/revocable/api/me").status_code == 200

    # revoke visitor -> their cookie stops working (data stays)
    vid = a.get("/a/revocable/api/me").json()["visitor_id"]
    assert a.put("/a/revocable/api/my/notes/n", json={"x": 1}).status_code == 200
    rv = admin.delete(f"/admin/v1/visitors/{vid}", headers=auth())
    assert rv.status_code == 200 and rv.json()["revoked_at"] is not None
    assert a.get("/a/revocable/api/me").status_code == 401
    assert a.put("/a/revocable/api/my/notes/n", json={"x": 2}).status_code == 401
    vis = admin.get(f"/admin/v1/artifacts/{art['id']}/visitors", headers=auth()).json()["items"]
    assert vis[0]["docs"] == 1  # data stays until deleted/reset

    # revoking the link kills every visitor minted from it
    share2 = create_share(admin, art, label="second")
    b, _ = visitor_client(viewer, share2["url"])
    assert b.get("/a/revocable/api/me").status_code == 200
    assert admin.delete(f"/admin/v1/shares/{share2['id']}", headers=auth()).status_code == 200
    assert b.get("/a/revocable/api/me").status_code == 401
    assert viewer.get(share2["url"].split("http://testserver", 1)[1]).status_code == 404

    # expired link cannot be redeemed
    share3 = create_share(admin, art, expires_in_seconds=60)
    conn = sqlite3.connect(svc.cfg.db_path)
    conn.execute("UPDATE shares SET expires_at = 1 WHERE id = ?", (share3["id"],))
    conn.commit()
    conn.close()
    v = TestClient(viewer.app, base_url="http://testserver", raise_server_exceptions=False)
    assert v.get(share3["url"].split("http://testserver", 1)[1]).status_code == 404

    # unknown token -> 404 page + auth.denied event
    assert viewer.get("/s/nope").status_code == 404
    denied = admin.get(
        "/admin/v1/events", params={"kind": "auth.denied"}, headers=auth()
    ).json()["items"]
    assert denied and all("nope" not in str(e) for e in denied)


def test_share_token_is_hashed_at_rest(admin, viewer, svc):
    art = publish(admin, "Hashed", slug="hashed")
    share = create_share(admin, art)
    token = share["url"].rsplit("/", 1)[1]
    conn = sqlite3.connect(svc.cfg.db_path)
    rows = conn.execute("SELECT token_hash FROM shares").fetchall()
    conn.close()
    assert rows and all(token not in r[0] for r in rows)
