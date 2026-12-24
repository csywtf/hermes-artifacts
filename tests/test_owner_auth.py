from __future__ import annotations

import sqlite3
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from conftest import auth, publish, visitor_client


def test_owner_url_redirects_to_hermes_login(admin, viewer):
    publish(admin, "Owned", slug="owned")
    r = viewer.get("/a/owned/", follow_redirects=False)
    assert r.status_code == 302
    loc = urlparse(r.headers["location"])
    assert loc.scheme == "http" and loc.netloc == "testserver" and loc.path == "/login"
    next_path = parse_qs(loc.query)["next"][0]
    assert next_path == "/plugins/hermes-artifacts/owner-bridge?slug=owned"
    # nothing was set on the browser
    assert "set-cookie" not in r.headers


def test_owner_code_is_single_use_and_expires(admin, viewer, svc):
    art = publish(admin, "Code page", slug="code-page")
    r = admin.post(f"/admin/v1/artifacts/{art['id']}/owner-codes", headers=auth())
    assert r.status_code == 200, r.text
    code = r.json()["code"]
    assert r.json()["url"].endswith(f"/o/{code}")
    assert r.json()["expires_in"] == 120

    v = TestClient(viewer.app, base_url="http://testserver", raise_server_exceptions=False)
    r = v.get(f"/o/{code}", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/a/code-page/"
    assert v.get("/a/code-page/").status_code == 200

    # single use: the same code cannot be replayed
    v2 = TestClient(viewer.app, base_url="http://testserver", raise_server_exceptions=False)
    assert v2.get(f"/o/{code}", follow_redirects=False).status_code == 404

    # expired code is refused
    r = admin.post(f"/admin/v1/artifacts/{art['id']}/owner-codes", headers=auth())
    old_code = r.json()["code"]
    conn = sqlite3.connect(svc.cfg.db_path)
    conn.execute("UPDATE owner_codes SET expires_at = 1")
    conn.commit()
    conn.close()
    v3 = TestClient(viewer.app, base_url="http://testserver", raise_server_exceptions=False)
    assert v3.get(f"/o/{old_code}", follow_redirects=False).status_code == 404

    # owner.signin events recorded
    ev = admin.get(
        "/admin/v1/events", params={"artifact_id": art["id"], "kind": "owner.signin"}, headers=auth()
    ).json()["items"]
    assert len(ev) == 1 and ev[0]["actor"] == "owner"


def test_share_link_page_mints_personal_link_without_cookie(admin, viewer):
    publish(admin, "Share page", slug="share-page")
    share = admin.post("/admin/v1/artifacts/share-page/shares", json={}, headers=auth()).json()
    v = TestClient(viewer.app, base_url="http://testserver", raise_server_exceptions=False)
    r = v.get(share["url"].split("http://testserver", 1)[1], follow_redirects=False)
    assert r.status_code == 200
    assert "set-cookie" not in r.headers  # minting only; the personal URL is the credential
    body = r.text
    assert "Your personal link is ready" in body
    assert 'id="copy"' in body and "Continue" in body
    assert "http://testserver/s/" in body
    assert "/a/" not in body.split('id="u">', 1)[1].split("</code>", 1)[0]


def test_personal_link_serves_page_in_place(admin, viewer):
    publish(admin, "Stay page", slug="stay-page")
    share = admin.post("/admin/v1/artifacts/stay-page/shares", json={}, headers=auth()).json()
    v, personal = visitor_client(viewer, share["url"])
    assert personal.startswith("/s/")

    # revisit the personal URL: served again in place (no redirect) and cookie refreshed
    again = v.get(personal, follow_redirects=False)
    assert again.status_code == 200
    assert "artifacts.js" in again.text
    assert "Hello" in again.text

    # the visitor can still see the artifact and use the API via their cookie
    assert v.get("/a/stay-page/").status_code == 200
    me = v.get("/a/stay-page/api/me")
    assert me.status_code == 200 and me.json()["visitor_id"].startswith("vis_")


def test_visitor_hitting_owner_url_is_served_not_redirected(admin, viewer):
    publish(admin, "Both", slug="both")
    share = admin.post("/admin/v1/artifacts/both/shares", json={}, headers=auth()).json()
    v, _ = visitor_client(viewer, share["url"])
    r = v.get("/a/both/", follow_redirects=False)
    assert r.status_code == 200
    assert "artifacts.js" in r.text


def test_owner_code_for_missing_artifact_is_404(admin, viewer):
    r = admin.post("/admin/v1/artifacts/nope/owner-codes", headers=auth())
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    assert viewer.get("/o/not-a-real-code", follow_redirects=False).status_code == 404


def test_hermes_origin_derivation():
    from artifactd.config import Config

    cfg = Config(
        data_dir=__import__("pathlib").Path("/tmp/x"),
        admin_token="t",
        cookie_secret="s",
        public_origin="https://eris-artifacts.csy.wtf",
    )
    assert cfg.hermes_login_origin() == "https://eris.csy.wtf"
    cfg2 = Config(
        data_dir=__import__("pathlib").Path("/tmp/x"),
        admin_token="t",
        cookie_secret="s",
        public_origin="https://eris-artifacts.csy.wtf",
        hermes_origin="https://hermes.example.test",
    )
    assert cfg2.hermes_login_origin() == "https://hermes.example.test"
