from __future__ import annotations

import base64
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
_TESTS = Path(__file__).resolve().parent
if str(_TESTS) not in sys.path:
    sys.path.insert(0, str(_TESTS))

import pytest
from fastapi.testclient import TestClient

from artifactd.admin import create_admin_app
from artifactd.config import Config
from artifactd.service import Service
from artifactd.viewer import create_viewer_app

ADMIN_TOKEN = "test-admin-token"


def b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


@pytest.fixture
def cfg(tmp_path):
    return Config(
        data_dir=tmp_path / "data",
        admin_token=ADMIN_TOKEN,
        cookie_secret="test-cookie-secret",
        public_origin="http://testserver",
        cookie_secure=False,
        audit_record_ip=False,
    )


@pytest.fixture
def svc(cfg):
    return Service(cfg)


@pytest.fixture
def admin(svc):
    return TestClient(create_admin_app(svc), raise_server_exceptions=False)


@pytest.fixture
def viewer(svc):
    return TestClient(create_viewer_app(svc), base_url="http://testserver", raise_server_exceptions=False)


def auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {ADMIN_TOKEN}"}


PAGE = "<!doctype html><html><head><meta charset='utf-8'><title>t</title></head><body><h1>Hello</h1></body></html>"


def publish(admin: TestClient, title: str = "Test Page", html: str = PAGE, slug: str | None = None):
    payload = {"title": title, "html": b64(html)}
    if slug:
        payload["slug"] = slug
    r = admin.post("/admin/v1/artifacts", json=payload, headers=auth())
    assert r.status_code == 201, r.text
    return r.json()


def owner_client(admin: TestClient, viewer: TestClient, slug: str) -> TestClient:
    """A viewer TestClient carrying an owner cookie (via the one-time owner-code flow)."""
    r = admin.post("/admin/v1/artifacts/{}/preview-token".format(slug), headers=auth())
    assert r.status_code == 200, r.text
    url = r.json()["url"]
    assert "/o/" in url
    path = url.split("http://testserver", 1)[1]
    v = TestClient(viewer.app, base_url="http://testserver", raise_server_exceptions=False)
    resp = v.get(path, follow_redirects=False)
    assert resp.status_code == 302, resp.text
    assert resp.headers["location"].startswith("/a/")
    resp2 = v.get(resp.headers["location"])
    assert resp2.status_code == 200, resp2.text
    return v


def visitor_client(viewer: TestClient, share_url: str) -> tuple[TestClient, str]:
    """Open a share link as a new visitor.

    Returns (client, personal_path). The client has already opened the personal
    link once (so it holds the visitor cookie and the artifact page loaded at /s/<token>).
    """
    import re as _re

    path = share_url.split("http://testserver", 1)[1]
    v = TestClient(viewer.app, base_url="http://testserver", raise_server_exceptions=False)
    r = v.get(path)
    assert r.status_code == 200, r.text
    m = _re.search(r"http://testserver(/s/[A-Za-z0-9_-]+)", r.text)
    assert m, r.text[:500]
    personal_path = m.group(1)
    r2 = v.get(personal_path, follow_redirects=False)
    assert r2.status_code == 200, r2.text
    assert "artifacts.js" in r2.text
    return v, personal_path
