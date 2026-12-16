"""
End-to-end integration and failure path test suite for storage API routes.
"""

import io
import os
import uuid
import pytest
from fastapi.testclient import TestClient
from app import app
from core.config import settings
from core import database, security
from services.encryption_service import get_encryption_service
from services.file_service import get_file_service


@pytest.fixture(autouse=True)
def reset_rate_limits():
    """Clear rate-limiting dictionary before each test to prevent 429 throttling."""
    security.rate_limit_storage.clear()


@pytest.fixture
def client(tmp_path, monkeypatch):
    """FastAPI TestClient instance configured with isolated storage/DB and CSRF headers."""
    up_dir = str(tmp_path / "uploads")
    gen_dir = str(tmp_path / "generated")
    db_path = str(tmp_path / "test_storage.db")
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


def test_storage_routes_happy_path(client):
    """Test full happy-path storage flow: upload -> seal -> analytics -> share decrypt."""
    file_content = b"Integration test payload data 12345."
    file_name = "integration_test.txt"

    # 1. Upload temporary file
    upload_res = client.post(
        "/upload",
        files={"file": (file_name, io.BytesIO(file_content), "text/plain")},
    )
    assert upload_res.status_code == 200
    upload_data = upload_res.json()
    assert upload_data["success"] is True
    temp_filename = upload_data["temp_filename"]

    # 2. Seal file with password
    password = "IntegrationPassword123!"
    seal_res = client.post(
        "/seal",
        json={
            "temp_filename": temp_filename,
            "password": password,
            "max_views": 5,
            "expiry_minutes": 1440,
            "storage_mode": "server",
        },
    )
    assert seal_res.status_code == 200
    seal_data = seal_res.json()
    assert seal_data["success"] is True
    assert seal_data["metadata"]["expires_at"] is not None
    token = seal_data["access_token"]
    analytics_key = seal_data["analytics_key"]
    assert token is not None

    # 3. Retrieve analytics using X-Analytics-Key header
    analytics_res = client.get(
        f"/analytics/{token}",
        headers={"X-Analytics-Key": analytics_key},
    )
    assert analytics_res.status_code == 200
    analytics_data = analytics_res.json()
    assert "total_accesses" in analytics_data

    # 4. Decrypt / access file via share route
    share_res = client.post(
        f"/share/{token}",
        json={"password": password},
    )
    assert share_res.status_code == 200
    assert share_res.content == file_content
    assert share_res.headers.get("Content-Type") in ("application/octet-stream", "text/plain")


def test_share_incorrect_password(client):
    """Verify share decrypt route returns 401 Unauthorized when given a wrong password."""
    file_content = b"Top secret data."
    file_name = "secret.txt"

    upload_res = client.post(
        "/upload",
        files={"file": (file_name, io.BytesIO(file_content), "text/plain")},
    )
    assert upload_res.status_code == 200
    temp_filename = upload_res.json()["temp_filename"]

    password = "RightPassword123!"
    seal_res = client.post(
        "/seal",
        json={
            "temp_filename": temp_filename,
            "password": password,
            "max_views": 5,
            "expiry_minutes": 1440,
            "storage_mode": "server",
        },
    )
    assert seal_res.status_code == 200
    token = seal_res.json()["access_token"]

    # Attempt decrypt with wrong password
    decrypt_res = client.post(
        f"/share/{token}",
        json={"password": "WrongPassword999!"},
    )
    assert decrypt_res.status_code in (401, 403)


def test_share_non_existent_token(client):
    """Verify share route returns 404 for a non-existent or invalid token."""
    random_token = str(uuid.uuid4())
    share_res = client.post(
        f"/share/{random_token}",
        json={"password": "SomePassword123!"},
    )
    assert share_res.status_code == 404


def test_seal_missing_temp_file(client):
    """Verify seal route returns 404 when given a non-existent temp_filename."""
    fake_temp_filename = f"{uuid.uuid4()}__non_existent_file.txt"
    seal_res = client.post(
        "/seal",
        json={
            "temp_filename": fake_temp_filename,
            "password": "Password123!",
            "max_views": 1,
            "expiry_minutes": 1440,
        },
    )
    assert seal_res.status_code == 404


def test_share_view_limit_exhaustion_and_burn(client):
    """Verify file self-destructs (410 Gone) after max_views limit is reached."""
    file_content = b"Single-view burn payload."
    file_name = "burn.txt"

    upload_res = client.post(
        "/upload",
        files={"file": (file_name, io.BytesIO(file_content), "text/plain")},
    )
    assert upload_res.status_code == 200
    temp_filename = upload_res.json()["temp_filename"]

    password = "BurnPassword123!"
    seal_res = client.post(
        "/seal",
        json={
            "temp_filename": temp_filename,
            "password": password,
            "max_views": 1,  # Single view only
            "expiry_minutes": 1440,
            "storage_mode": "server",
        },
    )
    assert seal_res.status_code == 200
    token = seal_res.json()["access_token"]

    # First view succeeds
    decrypt_res1 = client.post(
        f"/share/{token}",
        json={"password": password},
    )
    assert decrypt_res1.status_code == 200
    assert decrypt_res1.content == file_content

    # Second view fails (file burned)
    decrypt_res2 = client.post(
        f"/share/{token}",
        json={"password": password},
    )
    assert decrypt_res2.status_code in (404, 410)


def test_upload_oversized_file(client, monkeypatch):
    """Verify /upload rejects files exceeding max_file_size with 413 Payload Too Large."""
    monkeypatch.setattr(settings, "max_file_size", 100)  # 100 bytes limit
    large_content = b"X" * 200

    upload_res = client.post(
        "/upload",
        files={"file": ("large.txt", io.BytesIO(large_content), "text/plain")},
    )
    assert upload_res.status_code == 413


def test_password_whitespace_preserved_between_seal_and_decrypt(client):
    """BUG-002: Passwords with leading/trailing spaces must decrypt consistently on /share and /decrypt-upload."""
    payload = b"Whitespace password secret payload."
    password_with_spaces = "  SpacePass123!  "

    # 1. Server-side mode (/seal -> /share/{token})
    up1 = client.post(
        "/upload",
        files={"file": ("ws_server.txt", io.BytesIO(payload), "text/plain")},
    )
    assert up1.status_code == 200
    seal1 = client.post(
        "/seal",
        json={
            "temp_filename": up1.json()["temp_filename"],
            "password": password_with_spaces,
            "max_views": 2,
            "expiry_minutes": 60,
            "storage_mode": "server",
        },
    )
    assert seal1.status_code == 200
    token = seal1.json()["access_token"]

    share_res = client.post(f"/share/{token}", json={"password": password_with_spaces})
    assert share_res.status_code == 200
    assert share_res.content == payload

    # Stripped password must NOT match the spaced password
    wrong_res = client.post(f"/share/{token}", json={"password": password_with_spaces.strip()})
    assert wrong_res.status_code == 403

    # 2. Client-side mode (/seal -> /decrypt-upload)
    import base64
    up2 = client.post(
        "/upload",
        files={"file": ("ws_client.txt", io.BytesIO(payload), "text/plain")},
    )
    assert up2.status_code == 200
    seal2 = client.post(
        "/seal",
        json={
            "temp_filename": up2.json()["temp_filename"],
            "password": password_with_spaces,
            "expiry_minutes": 60,
            "storage_mode": "client",
        },
    )
    assert seal2.status_code == 200
    bar_bytes = base64.b64decode(seal2.json()["bar_data"])

    dec_res = client.post(
        "/decrypt-upload",
        files={"file": ("ws_client.bar", io.BytesIO(bar_bytes), "application/octet-stream")},
        data={"password": password_with_spaces},
    )
    assert dec_res.status_code == 200
    assert dec_res.content == payload


def test_share_expired_file_rejected_and_immediately_destroyed(client, monkeypatch):
    """TEST-001 & BE-006: Expired server-side files return 403 and are immediately deleted from DB and disk."""
    import os
    from datetime import datetime, timezone
    from core import database

    up_res = client.post(
        "/upload",
        files={"file": ("expiring.txt", io.BytesIO(b"expires soon"), "text/plain")},
    )
    assert up_res.status_code == 200
    temp_filename = up_res.json()["temp_filename"]

    seal_res = client.post(
        "/seal",
        json={
            "temp_filename": temp_filename,
            "max_views": 3,
            "expiry_minutes": 1,
            "storage_mode": "server",
        },
    )
    assert seal_res.status_code == 200
    token = seal_res.json()["access_token"]

    bar_path = os.path.join(settings.generated_dir, f"{token}.bar")
    assert os.path.exists(bar_path)

    from api.routes import share as share_route

    class FutureDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2099, 1, 1, tzinfo=tz or timezone.utc)

    monkeypatch.setattr(share_route, "datetime", FutureDatetime)

    res = client.post(f"/share/{token}", json={})
    assert res.status_code == 403
    assert "expired" in res.json()["detail"].lower()

    # BE-006: File removed from disk and marked destroyed in DB immediately
    assert not os.path.exists(bar_path)
    rec = client.portal.call(database.db.get_file_record, token)
    assert rec is None
