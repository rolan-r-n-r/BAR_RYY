"""Regression tests for database persistence failure handling (DB-001)."""

import io
import os
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock
import pytest
from fastapi.testclient import TestClient

from app import app
from core import database, security
from core.config import settings
from services.encryption_service import get_encryption_service
from services.file_service import get_file_service


@pytest.fixture(autouse=True)
def reset_rate_limits():
    security.rate_limit_storage.clear()


def test_seal_server_mode_rolls_back_bar_file_on_db_failure(tmp_path, monkeypatch):
    """DB-001: If create_file_record returns False, /seal must fail with 500 and leave no orphan .bar file."""
    gen_dir = str(tmp_path / "generated")
    up_dir = str(tmp_path / "uploads")
    db_path = str(tmp_path / "test_db_failures.db")
    os.makedirs(gen_dir, exist_ok=True)
    os.makedirs(up_dir, exist_ok=True)

    # Instantiate singletons BEFORE overriding settings so monkeypatch restores real defaults
    fs = get_file_service()
    es = get_encryption_service()

    monkeypatch.setenv("SQLITE_POOL_SIZE", "2")
    monkeypatch.setattr(settings, "generated_dir", gen_dir)
    monkeypatch.setattr(settings, "upload_dir", up_dir)
    monkeypatch.setattr(fs, "upload_dir", up_dir)
    monkeypatch.setattr(fs, "generated_dir", gen_dir)
    monkeypatch.setattr(fs, "_real_upload_dir", os.path.realpath(up_dir))
    monkeypatch.setattr(fs, "_real_generated_dir", os.path.realpath(gen_dir))
    monkeypatch.setattr(es, "generated_dir", gen_dir)
    monkeypatch.setattr(database.db, "db_path", db_path)
    monkeypatch.setattr(database.db, "_sqlite_pool", None)

    async def fake_create_file_record(**kwargs):
        return False

    with TestClient(app, headers={"X-Requested-With": "XMLHttpRequest"}) as client:
        upload_res = client.post(
            "/upload",
            files={"file": ("db_fail.txt", io.BytesIO(b"secret content"), "text/plain")},
        )
        assert upload_res.status_code == 200
        temp_filename = upload_res.json()["temp_filename"]

        monkeypatch.setattr(database.db, "create_file_record", fake_create_file_record)

        seal_res = client.post(
            "/seal",
            json={
                "temp_filename": temp_filename,
                "max_views": 1,
                "expiry_minutes": 60,
                "storage_mode": "server",
            },
        )
        assert seal_res.status_code == 500

    # Zero orphaned .bar files left on disk
    assert os.listdir(gen_dir) == []


def test_normalize_database_url_supports_postgres_scheme():
    """DB-003: postgres:// URLs must normalize to postgresql:// so IS_POSTGRES enables."""
    norm = database.normalize_database_url("postgres://user:pass@db.example.com:5432/bardb")
    assert norm == "postgresql://user:pass@db.example.com:5432/bardb"
    assert norm.startswith("postgresql://")
    assert database.normalize_database_url("sqlite:///./bar_files.db") == "sqlite:///./bar_files.db"


@pytest.mark.asyncio
async def test_postgres_get_expired_files_uses_naive_utc_param_not_now():
    """DB-002: PostgreSQL expiration query binds naive UTC datetime parameter instead of session-TZ NOW()."""
    db_inst = database.Database()
    db_inst.is_postgres = True

    captured = {}

    class FakeConn:
        async def fetch(self, sql, *args):
            captured["sql"] = sql
            captured["args"] = args
            return []

    class FakeAcquireCtx:
        async def __aenter__(self):
            return FakeConn()

        async def __aexit__(self, *args):
            return False

    fake_pool = MagicMock()
    fake_pool.acquire.return_value = FakeAcquireCtx()
    db_inst.pool = fake_pool

    await db_inst.get_expired_files()
    assert "NOW()" not in captured["sql"]
    assert "expires_at < $1" in captured["sql"]
    assert len(captured["args"]) == 1
    assert isinstance(captured["args"][0], datetime)
    assert captured["args"][0].tzinfo is None


@pytest.mark.asyncio
async def test_sqlite_dedup_returns_limit_hit_when_destroyed_and_handles_iso_suffixes(tmp_path):
    """DB-004 & DB-005: SQLite dedup checks destroyed/max_views limit_hit and parses Z/+00:00 expiry suffixes."""
    db_path = str(tmp_path / "test_db_parity.db")
    db_inst = database.Database()
    db_inst.is_postgres = False
    db_inst.db_path = db_path
    try:
        await db_inst._init_sqlite()

        # Create a 1-view file already past view 1 (destroyed=1) and one expired using 'Z' suffix
        tok_exhausted = "tok-exhausted-dedup"
        future_z = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat().replace("+00:00", "Z")
        await db_inst.create_file_record(
            token=tok_exhausted,
            filename="exhausted.txt",
            bar_filename="e.bar",
            file_path="/tmp/e.bar",
            metadata={"expires_at": future_z, "max_views": 1},
        )

        # First view consumes max_views=1 and sets destroyed=1
        ok1, rem1, dest1, new1, lim1 = await db_inst.atomic_try_increment_view_count(
            tok_exhausted,
            session_fingerprint="fp-same",
            view_refresh_minutes=10,
        )
        assert (ok1, rem1, dest1, new1, lim1) == (True, 0, True, True, False)

        # Immediate repeat from SAME fingerprint within refresh window must see limit_hit=True
        ok2, rem2, dest2, new2, lim2 = await db_inst.atomic_try_increment_view_count(
            tok_exhausted,
            session_fingerprint="fp-same",
            view_refresh_minutes=10,
        )
        assert ok2 is True
        assert new2 is False
        assert lim2 is True

        # DB-005: Expiration query compares parsed timestamps across both 'Z' and '+00:00' formats
        past_z = (datetime.now(timezone.utc) - timedelta(seconds=2)).isoformat().replace("+00:00", "Z")
        past_plus = (datetime.now(timezone.utc) - timedelta(seconds=2)).isoformat()
        await db_inst.create_file_record(
            token="tok-exp-z", filename="z.txt", bar_filename="z.bar", file_path="/tmp/z.bar",
            metadata={"expires_at": past_z, "max_views": 1},
        )
        await db_inst.create_file_record(
            token="tok-exp-plus", filename="p.txt", bar_filename="p.bar", file_path="/tmp/p.bar",
            metadata={"expires_at": past_plus, "max_views": 1},
        )
        expired = {r["token"] for r in await db_inst.get_expired_files()}
        assert {"tok-exp-z", "tok-exp-plus"}.issubset(expired)
        assert tok_exhausted not in expired
    finally:
        await db_inst.close()


@pytest.mark.asyncio
async def test_app_lifespan_shutdown_bounds_stalled_cleanup_task():
    """Verify lifespan shutdown bounds stalled cleanup_task cancellation rather than hanging."""
    import asyncio
    import time
    from unittest.mock import AsyncMock, patch
    from app import lifespan, app as fastapi_app

    async def _stalled_cleanup():
        while True:
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                # Simulate cleanup step lingering past cancel before exiting
                await asyncio.sleep(10)
                return

    mock_webhook_svc = MagicMock()
    mock_webhook_svc.close = AsyncMock()

    start = time.monotonic()
    with patch("services.cleanup.run_cleanup_loop", side_effect=_stalled_cleanup):
        with patch("services.analytics.init_httpx_client", new_callable=AsyncMock):
            with patch("core.database.init_database", new_callable=AsyncMock):
                with patch("core.database.close_database", new_callable=AsyncMock):
                    with patch("services.chat_service.close_chat_service", new_callable=AsyncMock):
                        with patch("services.analytics.close_httpx_client", new_callable=AsyncMock):
                            with patch("services.webhook_service.get_webhook_service", return_value=mock_webhook_svc):
                                with patch("core.security.close_redis_client"):
                                    with patch("services.chat_service.close_async_redis_client", new_callable=AsyncMock):
                                        async with lifespan(fastapi_app):
                                            pass
    elapsed = time.monotonic() - start
    assert elapsed < 4.0

