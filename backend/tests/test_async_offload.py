"""Regression tests verifying PBKDF2 and file I/O run off the asyncio event loop (PERF-001)."""

import asyncio
import base64
import io
import os
import threading
import time
import pytest
import httpx

from app import app
from core import security
from core.config import settings
from services.encryption_service import get_encryption_service
from services.file_service import get_file_service
from utils import crypto_utils


@pytest.fixture(autouse=True)
def reset_rate_limits():
    security.rate_limit_storage.clear()


@pytest.mark.asyncio
async def test_pbkdf2_offloaded_to_worker_thread_keeping_event_loop_responsive(tmp_path, monkeypatch):
    """PERF-001: Sealing and decrypting must execute PBKDF2 in a worker thread, not on the event loop thread."""
    up_dir = str(tmp_path / "uploads")
    gen_dir = str(tmp_path / "generated")
    os.makedirs(up_dir, exist_ok=True)
    os.makedirs(gen_dir, exist_ok=True)

    fs = get_file_service()
    es = get_encryption_service()

    monkeypatch.setattr(settings, "upload_dir", up_dir)
    monkeypatch.setattr(settings, "generated_dir", gen_dir)
    monkeypatch.setattr(fs, "upload_dir", up_dir)
    monkeypatch.setattr(fs, "generated_dir", gen_dir)
    monkeypatch.setattr(fs, "_real_upload_dir", os.path.realpath(up_dir))
    monkeypatch.setattr(fs, "_real_generated_dir", os.path.realpath(gen_dir))
    monkeypatch.setattr(es, "generated_dir", gen_dir)
    event_loop_thread_id = threading.get_ident()
    kdf_thread_ids = []
    orig_kdf = crypto_utils.derive_key_from_password

    def tracked_kdf(password, salt, iterations=1000):
        kdf_thread_ids.append(threading.get_ident())
        # Brief sleep to simulate CPU work and verify concurrent tasks still tick
        time.sleep(0.05)
        return orig_kdf(password, salt, iterations=1000)

    monkeypatch.setattr(crypto_utils, "derive_key_from_password", tracked_kdf)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        headers = {"X-Requested-With": "XMLHttpRequest"}

        up = await client.post(
            "/upload",
            files={"file": ("offload.txt", io.BytesIO(b"hello offload"), "text/plain")},
            headers=headers,
        )
        assert up.status_code == 200
        temp_filename = up.json()["temp_filename"]

        # Concurrently run an event-loop heartbeat task during /seal
        ticks = 0

        async def heartbeat():
            nonlocal ticks
            for _ in range(5):
                await asyncio.sleep(0.01)
                ticks += 1

        hb_task = asyncio.create_task(heartbeat())
        seal_res = await client.post(
            "/seal",
            json={
                "temp_filename": temp_filename,
                "password": "OffloadPassword123!",
                "expiry_minutes": 30,
                "storage_mode": "client",
            },
            headers=headers,
        )
        await hb_task

        assert seal_res.status_code == 200
        assert ticks >= 2
        assert len(kdf_thread_ids) == 1
        assert kdf_thread_ids[0] != event_loop_thread_id

        # Now test /decrypt-upload runs off the event loop thread too
        bar_bytes = base64.b64decode(seal_res.json()["bar_data"])
        dec_res = await client.post(
            "/decrypt-upload",
            files={"file": ("offload.bar", io.BytesIO(bar_bytes), "application/octet-stream")},
            data={"password": "OffloadPassword123!"},
            headers=headers,
        )
        assert dec_res.status_code == 200
        assert dec_res.content == b"hello offload"
        assert len(kdf_thread_ids) == 2
        assert kdf_thread_ids[1] != event_loop_thread_id
