"""Regression tests verifying server-side share tokens cannot be bypassed via client-mode routes (SEC-001)."""

import io
import os
import uuid
import pytest
from fastapi.testclient import TestClient

from app import app
from core import database, security
from core.config import settings
from services.encryption_service import get_encryption_service
from services.file_service import get_file_service
from utils import crypto_utils
from storage import client_storage, server_storage


@pytest.fixture(autouse=True)
def reset_rate_limits():
    """Clear rate-limit buckets before each test."""
    security.rate_limit_storage.clear()


@pytest.fixture
def client(tmp_path, monkeypatch):
    """FastAPI TestClient configured with isolated tmp_path storage/DB, CSRF header, and lifespan."""
    up_dir = str(tmp_path / "uploads")
    gen_dir = str(tmp_path / "generated")
    db_path = str(tmp_path / "test_isolation.db")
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


def test_server_side_token_blocked_on_legacy_decrypt_info_and_download(client, monkeypatch):
    """SEC-001: Server-side files with 2FA/view_only cannot be accessed via /decrypt/{id}, /info/{id}, or /download/{id}."""
    monkeypatch.setenv("BREVO_API_KEY", "test-brevo-key")
    monkeypatch.setenv("FROM_EMAIL", "noreply@example.com")
    payload = b"Confidential 2FA-protected server payload."
    upload_res = client.post(
        "/upload",
        files={"file": ("secret_report.txt", io.BytesIO(payload), "text/plain")},
    )
    assert upload_res.status_code == 200
    temp_filename = upload_res.json()["temp_filename"]

    seal_res = client.post(
        "/seal",
        json={
            "temp_filename": temp_filename,
            "max_views": 3,
            "expiry_minutes": 60,
            "view_only": True,
            "storage_mode": "server",
            "require_otp": True,
            "otp_emails": ["recipient@example.com"],
        },
    )
    assert seal_res.status_code == 200
    token = seal_res.json()["access_token"]
    analytics_key = seal_res.json()["analytics_key"]

    # Legacy client endpoints must refuse server-side token
    decrypt_res = client.post(f"/decrypt/{token}", json={})
    assert decrypt_res.status_code == 404

    info_res = client.get(f"/info/{token}")
    assert info_res.status_code == 404

    download_res = client.get(f"/download/{token}")
    assert download_res.status_code == 404

    # Normal server share still enforces OTP (not destroyed or bypassed by /decrypt attempt)
    share_res = client.post(f"/share/{token}", json={})
    assert share_res.status_code == 403

    # Analytics should show zero accesses consumed
    analytics_res = client.get(
        f"/analytics/{token}",
        headers={"X-Analytics-Key": analytics_key},
    )
    assert analytics_res.status_code == 200
    assert analytics_res.json()["total_accesses"] == 0


def test_server_mode_container_without_db_row_still_blocked(client, tmp_path, monkeypatch):
    """SEC-001 defense-in-depth: metadata storage_mode='server' is rejected on /decrypt and /info even if DB row is absent."""
    gen_dir = str(tmp_path / "generated")
    os.makedirs(gen_dir, exist_ok=True)
    monkeypatch.setattr(settings, "generated_dir", gen_dir)

    from services.file_service import get_file_service
    fs = get_file_service()
    monkeypatch.setattr(fs, "generated_dir", gen_dir)
    monkeypatch.setattr(fs, "_real_generated_dir", os.path.realpath(gen_dir))

    bar_id = str(uuid.uuid4())
    content = b"Orphan server container"
    meta = server_storage.create_server_metadata(
        filename="orphan.txt",
        max_views=1,
        expiry_minutes=0,
        password_protected=False,
    )
    meta["file_hash"] = crypto_utils.calculate_file_hash(content)
    key = crypto_utils.generate_key()
    bar_bytes = crypto_utils.pack_bar_file(crypto_utils.encrypt_file(content, key), meta, key)
    with open(os.path.join(gen_dir, f"{bar_id}.bar"), "wb") as f:
        f.write(bar_bytes)

    assert client.post(f"/decrypt/{bar_id}", json={}).status_code == 404
    assert client.get(f"/info/{bar_id}").status_code == 404
    assert client.get(f"/download/{bar_id}").status_code == 404


def test_client_mode_container_still_works_on_info_and_decrypt(client, tmp_path, monkeypatch):
    """Regression: legitimate client-mode containers still work on /info/{id} and /decrypt/{id}."""
    gen_dir = str(tmp_path / "generated")
    os.makedirs(gen_dir, exist_ok=True)
    monkeypatch.setattr(settings, "generated_dir", gen_dir)

    from services.file_service import get_file_service
    fs = get_file_service()
    monkeypatch.setattr(fs, "generated_dir", gen_dir)
    monkeypatch.setattr(fs, "_real_generated_dir", os.path.realpath(gen_dir))

    bar_id = str(uuid.uuid4())
    content = b"Client-mode payload"
    meta = client_storage.create_client_metadata(
        filename="client.txt",
        expiry_minutes=0,
        password_protected=False,
    )
    meta["file_hash"] = crypto_utils.calculate_file_hash(content)
    key = crypto_utils.generate_key()
    bar_bytes = crypto_utils.pack_bar_file(crypto_utils.encrypt_file(content, key), meta, key)
    with open(os.path.join(gen_dir, f"{bar_id}.bar"), "wb") as f:
        f.write(bar_bytes)

    info_res = client.get(f"/info/{bar_id}")
    assert info_res.status_code == 200
    assert info_res.json()["filename"] == "client.txt"

    dl_res = client.get(f"/download/{bar_id}")
    assert dl_res.status_code == 200

    decrypt_res = client.post(f"/decrypt/{bar_id}", json={})
    assert decrypt_res.status_code == 200
    assert decrypt_res.content == content
