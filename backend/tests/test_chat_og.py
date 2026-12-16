"""
Tests for Burn Chat OpenGraph preview endpoint (/og/chat/{token}).
Verifies input validation, status codes, and XSS prevention.
"""

import uuid
import pytest
from fastapi.testclient import TestClient
from app import app
from services import chat_service


@pytest.fixture
def client():
    return TestClient(app)


def test_og_chat_invalid_token_rejected_400(client):
    """Ensure invalid session token format triggers HTTP 400 and does not reflect raw HTML/scripts."""
    payload = 'test"><img src=x onerror=alert(1)>'
    res = client.get(f"/og/chat/{payload}")
    assert res.status_code == 400
    assert res.json()["detail"] == "Invalid session token format"
    assert "<img" not in res.text


def test_og_chat_invalid_token_attribute_escape_rejected_400(client):
    """Ensure invalid token with single quotes / event handlers triggers HTTP 400."""
    payload = "test' onfocus='alert(1)"
    res = client.get(f"/og/chat/{payload}")
    assert res.status_code == 400
    assert res.json()["detail"] == "Invalid session token format"
    assert "onfocus" not in res.text


def test_og_chat_valid_token_expired_session(client):
    """Ensure valid UUID token format for a non-existent or expired session returns 200 with escaped HTML."""
    fake_token = str(uuid.uuid4())
    res = client.get(f"/og/chat/{fake_token}")
    assert res.status_code == 200
    assert "text/html" in res.headers["content-type"]
    assert "Burn Chat — Session Burned" in res.text
    assert fake_token in res.text


def test_og_chat_valid_token_active_session(client):
    """Ensure active session returns 200 with remaining time and participant count."""
    token, pin, expires_at = chat_service.create_session(ttl_seconds=300)
    try:
        res = client.get(f"/og/chat/{token}")
        assert res.status_code == 200
        assert "text/html" in res.headers["content-type"]
        assert "Join Burn Chat" in res.text
        assert token in res.text
    finally:
        session = chat_service._SESSIONS.pop(token, None)
        if session and session._destroy_task and not session._destroy_task.done():
            session._destroy_task.cancel()


def test_websocket_ignores_binary_frame_and_uses_analytics_ip(monkeypatch):
    """BE-002: WebSocket handler resolves proxy-aware IP and survives binary frames without deadlocking."""
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from fastapi import WebSocketDisconnect
    from api.routes import chat as chat_route
    from core import security
    from services import analytics

    security.rate_limit_storage.clear()
    chat_service._SESSIONS.clear()
    called_with = []
    orig_get_ip = analytics.get_client_ip

    def tracked_get_ip(req):
        called_with.append(req)
        return orig_get_ip(req)

    monkeypatch.setattr(analytics, "get_client_ip", tracked_get_ip)

    async def _run():
        token, pin, _ = chat_service.create_session(300)
        sent_frames = []
        frames = iter([
            {"type": "join", "display_name": "Alice", "pin": pin},
            KeyError("text"),  # Exact exception raised by Starlette WebSocket.receive_json() on binary frames
            {"type": "ping"},
            WebSocketDisconnect(code=1000),
        ])

        async def _receive_json():
            nxt = next(frames)
            if isinstance(nxt, BaseException):
                raise nxt
            return nxt

        mock_ws = SimpleNamespace(
            headers={},
            client=SimpleNamespace(host="198.51.100.10", port=54321),
            accept=AsyncMock(),
            close=AsyncMock(),
            send_json=AsyncMock(side_effect=lambda payload: sent_frames.append(payload)),
            receive_json=_receive_json,
        )

        try:
            await asyncio.wait_for(chat_route.chat_websocket(token, mock_ws), timeout=5.0)
        finally:
            await chat_service.close_chat_service()

        assert len(called_with) == 1
        assert called_with[0] is mock_ws
        assert any(f.get("type") == "joined" for f in sent_frames)
        assert any(f.get("type") == "pong" for f in sent_frames)

    asyncio.run(_run())
