"""Security header tests (SEC-002)."""

import io
import os
import pytest
from fastapi.testclient import TestClient

from app import app
from core import database, security
from core.config import settings
from services.encryption_service import get_encryption_service
from services.file_service import get_file_service


@pytest.fixture(autouse=True)
def reset_rate_limits():
    """Clear rate-limit buckets before each test."""
    security.rate_limit_storage.clear()


@pytest.fixture
def client(tmp_path, monkeypatch):
    """FastAPI TestClient configured with isolated tmp_path storage/DB and CSRF headers."""
    up_dir = str(tmp_path / "uploads")
    gen_dir = str(tmp_path / "generated")
    db_path = str(tmp_path / "test_headers.db")
    os.makedirs(up_dir, exist_ok=True)
    os.makedirs(gen_dir, exist_ok=True)

    fs = get_file_service()
    es = get_encryption_service()

    monkeypatch.setenv("SQLITE_POOL_SIZE", "2")
    monkeypatch.setattr(settings, "upload_dir", up_dir)
    monkeypatch.setattr(settings, "generated_dir", gen_dir)
    monkeypatch.setattr(fs, "upload_dir", up_dir)
    monkeypatch.setattr(fs, "generated_dir", gen_dir)
    monkeypatch.setattr(fs, "_real_upload_dir", os.path.realpath(up_dir))
    monkeypatch.setattr(fs, "_real_generated_dir", os.path.realpath(gen_dir))
    monkeypatch.setattr(es, "generated_dir", gen_dir)
    monkeypatch.setattr(database.db, "db_path", db_path)
    monkeypatch.setattr(database.db, "_sqlite_pool", None)

    with TestClient(app, headers={"X-Requested-With": "XMLHttpRequest"}) as test_client:
        yield test_client


def test_share_view_only_preserves_sandbox_csp_header(client):
    """SEC-002: add_security_headers_middleware must not overwrite view_only sandbox CSP."""
    xml_payload = b'<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><script>alert(1)</script></html>'
    upload_res = client.post(
        "/upload",
        files={"file": ("payload.xml", io.BytesIO(xml_payload), "application/xml")},
    )
    assert upload_res.status_code == 200
    temp_filename = upload_res.json()["temp_filename"]

    seal_res = client.post(
        "/seal",
        json={
            "temp_filename": temp_filename,
            "max_views": 2,
            "expiry_minutes": 60,
            "view_only": True,
            "storage_mode": "server",
        },
    )
    assert seal_res.status_code == 200
    token = seal_res.json()["access_token"]

    share_res = client.post(f"/share/{token}", json={})
    assert share_res.status_code == 200
    assert share_res.headers.get("Content-Security-Policy") == "sandbox; default-src 'none';"


def test_default_route_receives_default_csp_header():
    """Non-sandbox routes still receive the default application CSP."""
    # Health route serves a static response through middleware without needing DB/cleanup lifespan
    no_lifespan_client = TestClient(app, headers={"X-Requested-With": "XMLHttpRequest"})
    res = no_lifespan_client.get("/health")
    assert res.status_code == 200
    csp = res.headers.get("Content-Security-Policy", "")
    assert "default-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp
    assert res.headers.get("Cross-Origin-Resource-Policy") == "cross-origin"
    assert res.headers.get("Cross-Origin-Embedder-Policy") == "credentialless"


def test_proxy_headers_middleware_is_outermost():
    """BE-001: ProxyHeadersMiddleware must be outermost (index 0 in user_middleware LIFO stack)."""
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
    if app.user_middleware:
        middleware_classes = [m.cls for m in app.user_middleware]
        if ProxyHeadersMiddleware in middleware_classes:
            assert middleware_classes[0] is ProxyHeadersMiddleware
