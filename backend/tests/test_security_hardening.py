"""Security hardening tests for server-side upload inspection, cache headers, and origin safety."""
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
def reset_limits():
    security.rate_limit_storage.clear()


@pytest.fixture
def client(tmp_path, monkeypatch):
    up_dir = str(tmp_path / "uploads")
    gen_dir = str(tmp_path / "generated")
    db_path = str(tmp_path / "test_hardening.db")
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


def test_backend_rejects_disguised_executable_upload(client):
    """Direct API upload of MZ/ELF executable renamed as .pdf or .txt must fail server-side."""
    mz_payload = b"MZ\x90\x00\x03\x00\x00\x00This program cannot be run in DOS mode"
    res = client.post(
        "/upload",
        files={"file": ("invoice.pdf", io.BytesIO(mz_payload), "application/pdf")},
    )
    assert res.status_code == 400
    assert "Security violation" in res.json()["detail"]

    elf_payload = b"\x7fELF\x02\x01\x01\x00binary-payload"
    res_elf = client.post(
        "/upload",
        files={"file": ("readme.txt", io.BytesIO(elf_payload), "text/plain")},
    )
    assert res_elf.status_code == 400
    assert "Security violation" in res_elf.json()["detail"]


def test_backend_rejects_spoofed_pdf_magic_bytes(client):
    """Direct API upload of plain text claiming .pdf extension must be rejected."""
    res = client.post(
        "/upload",
        files={"file": ("fake.pdf", io.BytesIO(b"Plaintext pretending to be a PDF"), "application/pdf")},
    )
    assert res.status_code == 400
    assert "PDF format" in res.json()["detail"]


def test_backend_rejects_malicious_svg_and_accepts_clean_svg(client):
    """SVG files with embedded scripts, handlers, or foreignObject are rejected server-side."""
    evil_svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    res_bad = client.post(
        "/upload",
        files={"file": ("diagram.svg", io.BytesIO(evil_svg), "image/svg+xml")},
    )
    assert res_bad.status_code == 400
    assert "active content" in res_bad.json()["detail"].lower()

    onload_svg = b'<svg xmlns="http://www.w3.org/2000/svg" onload="fetch(\'https://evil.test\')"><rect width="10" height="10"/></svg>'
    res_onload = client.post(
        "/upload",
        files={"file": ("badge.svg", io.BytesIO(onload_svg), "image/svg+xml")},
    )
    assert res_onload.status_code == 400

    clean_svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20"><circle cx="10" cy="10" r="8" fill="#B4791E"/></svg>'
    res_ok = client.post(
        "/upload",
        files={"file": ("clean.svg", io.BytesIO(clean_svg), "image/svg+xml")},
    )
    assert res_ok.status_code == 200


def test_security_headers_enforce_no_store_cache_and_object_src_none(client):
    """Sensitive API endpoints include Cache-Control: no-store and CSP object-src 'none'."""
    up_res = client.post(
        "/upload",
        files={"file": ("note.txt", io.BytesIO(b"private note"), "text/plain")},
    )
    assert up_res.status_code == 200
    assert "no-store" in up_res.headers.get("Cache-Control", "")
    assert up_res.headers.get("Pragma") == "no-cache"
    assert "object-src 'none'" in up_res.headers.get("Content-Security-Policy", "")

    temp_filename = up_res.json()["temp_filename"]
    seal_res = client.post(
        "/seal",
        json={"temp_filename": temp_filename, "max_views": 2, "expiry_minutes": 30, "storage_mode": "server"},
    )
    assert seal_res.status_code == 200
    assert "no-store" in seal_res.headers.get("Cache-Control", "")
    token = seal_res.json()["access_token"]
    analytics_key = seal_res.json()["analytics_key"]

    ana_res = client.get(f"/analytics/{token}", headers={"X-Analytics-Key": analytics_key})
    assert ana_res.status_code == 200
    assert "no-store" in ana_res.headers.get("Cache-Control", "")


def test_seal_ignores_untrusted_origin_when_frontend_url_unset(client, monkeypatch):
    """/seal must not reflect arbitrary Origin headers into generated share_url."""
    monkeypatch.setattr(settings, "frontend_url", "")
    up_res = client.post(
        "/upload",
        files={"file": ("origin.txt", io.BytesIO(b"hello"), "text/plain")},
    )
    assert up_res.status_code == 200
    temp_filename = up_res.json()["temp_filename"]

    # Send allowed X-Requested-With; test direct ASGI/TestClient without browser Origin poisoning
    seal_res = client.post(
        "/seal",
        json={"temp_filename": temp_filename, "max_views": 1, "expiry_minutes": 10, "storage_mode": "server"},
        headers={"Referer": "https://evil-phishing.example/steal"},
    )
    assert seal_res.status_code == 403  # CSRFGuard blocks untrusted Referer outright

    # With allowed origin header matching allowed_origins
    seal_ok = client.post(
        "/seal",
        json={"temp_filename": temp_filename, "max_views": 1, "expiry_minutes": 10, "storage_mode": "server"},
        headers={"Origin": "http://localhost:5173"},
    )
    assert seal_ok.status_code == 200
    assert seal_ok.json()["share_url"].startswith("http://localhost:5173/share/")


def test_backend_rejects_obfuscated_svg_and_bom_disguised_executable(client):
    """Entity-obfuscated SVG schemes, animate href mutations, remote <use>, and BOM-prefixed MZ must fail."""
    entity_svg = b'<svg xmlns="http://www.w3.org/2000/svg"><a href="&#x6a;avascript:alert(1)"><rect width="10" height="10"/></a></svg>'
    res_ent = client.post(
        "/upload",
        files={"file": ("entity.svg", io.BytesIO(entity_svg), "image/svg+xml")},
    )
    assert res_ent.status_code == 400

    anim_svg = b'<svg xmlns="http://www.w3.org/2000/svg"><animate attributeName="href" to="javascript:alert(1)"/></svg>'
    res_anim = client.post(
        "/upload",
        files={"file": ("anim.svg", io.BytesIO(anim_svg), "image/svg+xml")},
    )
    assert res_anim.status_code == 400

    remote_svg = b'<svg xmlns="http://www.w3.org/2000/svg"><use href="https://evil.example/sprite.svg#icon"/></svg>'
    res_remote = client.post(
        "/upload",
        files={"file": ("remote.svg", io.BytesIO(remote_svg), "image/svg+xml")},
    )
    assert res_remote.status_code == 400

    bom_mz = b"\xef\xbb\xbfMZ\x90\x00\x03\x00executable"
    res_bom = client.post(
        "/upload",
        files={"file": ("bom.txt", io.BytesIO(bom_mz), "text/plain")},
    )
    assert res_bom.status_code == 400
    assert "Security violation" in res_bom.json()["detail"]

    null_txt = b"Hello\x00World"
    res_null = client.post(
        "/upload",
        files={"file": ("nullmid.txt", io.BytesIO(null_txt), "text/plain")},
    )
    assert res_null.status_code == 400
